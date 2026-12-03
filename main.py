import socket

_orig_getaddrinfo = socket.getaddrinfo
def _ipv4_getaddrinfo(*args, **kwargs):
    return [res for res in _orig_getaddrinfo(*args, **kwargs) if res[0] == socket.AF_INET]
socket.getaddrinfo = _ipv4_getaddrinfo

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

from google.adk.agents import SequentialAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.discovery import discovery_agent
from agents.judge import judge_agent
from config import settings
from schemas.lead_schema import CleanedLeadInput, JudgedLeadOutput
from tools.google_sheets_tool import bulk_sync_leads_to_google_sheet, sync_lead_to_google_sheet
from tools.judge_guardrails import apply_deterministic_guardrails
from tools.parser_tool import extract_names_from_text, load_and_filter_new_leads, normalize_single_lead
from tools.state_store import LeadStateStore
from tools.token_tracker import PipelineTokenTracker

APP_NAME = "lead_enrichment_pipeline"
USER_ID = "batch_worker"

# Top-level ADK Sequential Pipeline (stage-optimized: skips redundant extractor LLM call)
lead_enrichment_pipeline = SequentialAgent(
    name="lead_enrichment_pipeline",
    description="Sequential workflow: Unified Discovery -> Lead Judge.",
    sub_agents=[
        discovery_agent,
        judge_agent,
    ],
)


def build_compact_lead_payload(lead: CleanedLeadInput) -> str:
    """Serialize CleanedLeadInput to a lean JSON string without duplicated or empty fields."""
    payload: Dict[str, Any] = {
        "project_id": lead.project_id,
        "buyer_name": lead.buyer_share_name,
        "city": lead.city_string,
        "postcode": lead.postcode,
        "country": lead.country,
        "category": lead.project_title,
        "track": lead.discovery_track,
    }

    ei = lead.email_info
    if ei.is_consumer_provider:
        payload["email"] = f"{ei.raw_email} (consumer: {ei.consumer_provider})"
    else:
        email_mask: Dict[str, Any] = {
            "raw": ei.raw_email,
            "tld": ei.detected_tld,
            "root_len": ei.detected_root_domain_length,
            "root_start": ei.root_starts_with,
        }
        if ei.root_ends_with:
            email_mask["root_end"] = ei.root_ends_with
        if ei.local_has_mask:
            email_mask["local"] = f"{ei.local_first_char}*{ei.local_last_char} (len={ei.local_exact_length})"
        if ei.is_academic:
            email_mask["academic"] = True
        if ei.is_government:
            email_mask["government"] = True
        payload["email_mask"] = email_mask

    if lead.phone_prefix:
        payload["phone_prefix"] = f"{lead.phone_prefix} ({lead.phone_type})" if lead.phone_type else lead.phone_prefix

    detail_text = lead.full_description or lead.project_detail
    if detail_text:
        if len(detail_text) > 450:
            trimmed = detail_text[:450]
            last_sp = trimmed.rfind(" ")
            if last_sp > 320:
                trimmed = trimmed[:last_sp]
            payload["detail"] = trimmed + "..."
        else:
            payload["detail"] = detail_text

    if lead.business_scale:
        payload["scale"] = lead.business_scale
    if lead.budget:
        payload["budget"] = lead.budget
    if lead.is_tender_opportunity:
        payload["is_tender"] = True
    if lead.unmasked_urls:
        payload["unmasked_urls"] = lead.unmasked_urls
    if lead.obfuscated_contacts:
        payload["obfuscated_contacts"] = lead.obfuscated_contacts
    if lead.attached_images:
        payload["attached_images"] = lead.attached_images

    extracted_names = extract_names_from_text(
        lead.project_detail,
        custom_fields=lead.custom_fields,
        buyer_name=lead.buyer_share_name,
    )
    if extracted_names:
        payload["extracted_names"] = extracted_names

    skip_cf_keys = {
        "What type of business is this for?",
        "What is your estimated budget for this project?",
        "How likely are you to make a hiring decision?",
        "When would you like the website to go live/be updated?",
        "Will you require ongoing website maintenance?",
    }
    useful_cf = {
        k: v for k, v in (lead.custom_fields or {}).items()
        if k not in skip_cf_keys and v and v.lower() not in (detail_text or "").lower()
    }
    if useful_cf:
        payload["custom_fields"] = useful_cf

    clean_payload = {k: v for k, v in payload.items() if v is not None and v != ""}
    return json.dumps(clean_payload, ensure_ascii=False, separators=(",", ":"))


def parse_final_lead_state(raw_final: Any, project_id: int) -> Dict[str, Any]:
    """Normalize session.state['final_lead'] into a validated JudgedLeadOutput dict."""
    if isinstance(raw_final, JudgedLeadOutput):
        data = raw_final.model_dump()
    elif isinstance(raw_final, dict):
        data = dict(raw_final)
    elif isinstance(raw_final, str):
        data = json.loads(raw_final)
    else:
        raise ValueError(f"Unexpected final_lead payload type: {type(raw_final)}")

    data["project_id"] = project_id
    validated = JudgedLeadOutput.model_validate(data)
    return validated.model_dump()


async def _run_stage_with_retry(
    project_id: int,
    stage_name: str,
    stage_runner: Runner,
    session_service: InMemorySessionService,
    message: types.Content,
    initial_state: Dict[str, Any],
    output_key: str,
    tracker: Optional[PipelineTokenTracker],
    token_totals: List[int],
    timeout_sec: float = 90.0,
) -> Any:
    """Execute a single pipeline stage with isolated transient-error retries (never repeats earlier stages)."""
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        session_id = f"lead_{project_id}_{stage_name}_a{attempt}"
        await session_service.create_session(
            app_name=APP_NAME,
            user_id=USER_ID,
            session_id=session_id,
            state=dict(initial_state),
        )

        async def _execute_stage() -> Optional[str]:
            last_author = ""
            last_text: Optional[str] = None
            async for event in stage_runner.run_async(
                user_id=USER_ID,
                session_id=session_id,
                new_message=message,
            ):
                author = getattr(event, "author", None) or ""
                usage = getattr(event, "usage_metadata", None)
                if usage:
                    if tracker:
                        p_cnt, o_cnt = tracker.record_usage(project_id, author, usage)
                    else:
                        p_cnt = getattr(usage, "prompt_token_count", 0) or 0
                        o_cnt = getattr(usage, "candidates_token_count", 0) or 0
                    token_totals[0] += p_cnt
                    token_totals[1] += o_cnt

                if author and author != last_author:
                    print(f"   -> [{project_id}] Agent active: {author}")
                    last_author = author

                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if getattr(part, "function_call", None):
                            print(f"      * Tool call ({author}): {part.function_call.name}")
                        elif getattr(part, "text", None):
                            last_text = part.text
            return last_text

        try:
            fallback_text = await asyncio.wait_for(_execute_stage(), timeout=timeout_sec)
            completed_session = await session_service.get_session(
                app_name=APP_NAME,
                user_id=USER_ID,
                session_id=session_id,
            )
            val = completed_session.state.get(output_key) if completed_session else None
            return val if val is not None else fallback_text
        except Exception as exc:
            err_str = str(exc)
            is_transient = any(
                code in err_str for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
            )
            if is_transient and attempt < max_attempts:
                wait_sec = attempt * 6
                print(
                    f"[RETRY] Lead {project_id} ({stage_name}) hit temporary API demand spike "
                    f"(attempt {attempt}/{max_attempts}). Waiting {wait_sec}s..."
                )
                await asyncio.sleep(wait_sec)
                continue
            raise


async def enrich_single_lead(
    lead: CleanedLeadInput,
    runner: Optional[Runner],
    session_service: InMemorySessionService,
    store: LeadStateStore,
    semaphore: asyncio.Semaphore,
    tracker: Optional[PipelineTokenTracker] = None,
    persist_to_db: bool = True,
    discovery_runner: Optional[Runner] = None,
    judge_runner: Optional[Runner] = None,
) -> Optional[Dict[str, Any]]:
    """Run one CleanedLeadInput through Discovery -> Judge with stage-isolated retries and guardrails."""
    async with semaphore:
        # Check buyer deduplication
        if lead.buyer_user_id:
            existing_enrichment = store.get_enriched_by_buyer_user_id(lead.buyer_user_id)
            if existing_enrichment:
                print(
                    f"[DEDUP] Buyer {lead.buyer_user_id} ({lead.buyer_share_name}) previously enriched "
                    f"in project {existing_enrichment.get('project_id')}. Reusing profile without API calls."
                )
                reused_dict = dict(existing_enrichment)
                reused_dict["project_id"] = lead.project_id
                reused_dict["project_detail"] = lead.project_detail
                reused_dict["full_description"] = lead.full_description or lead.project_detail
                reused_dict["lead_category"] = lead.project_title
                reused_dict["budget"] = lead.budget

                final_model = apply_deterministic_guardrails(reused_dict, lead)
                final_data = final_model.model_dump()

                if persist_to_db:
                    store.save_lead_result(
                        project_id=lead.project_id,
                        status="dedup_reused",
                        signal_tier=lead.signal_tier,
                        buyer_user_id=lead.buyer_user_id,
                        result_payload=final_data,
                    )
                if tracker:
                    tracker.record_dedup(lead.project_id)
                    tracker.record_lead_finished(lead.project_id, status="dedup_reused")
                    print(tracker.get_lead_summary(lead.project_id))
                return final_data

        compact_lead = build_compact_lead_payload(lead)
        disc_message = types.Content(
            role="user",
            parts=[types.Part(text=f"Enrich this lead:\n{compact_lead}")],
        )

        print(f"[START] Lead {lead.project_id} ({lead.buyer_share_name} | {lead.city_string}) [tier={lead.signal_tier}]")

        token_totals = [0, 0]  # [prompt_tokens, output_tokens]
        active_disc_runner = discovery_runner or Runner(
            agent=discovery_agent, app_name=APP_NAME, session_service=session_service
        )
        active_judge_runner = judge_runner or Runner(
            agent=judge_agent, app_name=APP_NAME, session_service=session_service
        )

        try:
            # Stage 1: Discovery (only retries Discovery on 503)
            findings = await _run_stage_with_retry(
                project_id=lead.project_id,
                stage_name="discovery",
                stage_runner=active_disc_runner,
                session_service=session_service,
                message=disc_message,
                initial_state={"lead_brief": compact_lead},
                output_key="discovery_findings",
                tracker=tracker,
                token_totals=token_totals,
                timeout_sec=120.0,
            )

            # Stage 2: Judge (only retries Judge on 503; never re-runs Discovery!)
            judge_message = types.Content(
                role="user",
                parts=[types.Part(text=f"Discovery findings:\n{findings or 'No findings.'}")],
            )
            raw_final = await _run_stage_with_retry(
                project_id=lead.project_id,
                stage_name="judge",
                stage_runner=active_judge_runner,
                session_service=session_service,
                message=judge_message,
                initial_state={"lead_brief": compact_lead},
                output_key="final_lead",
                tracker=tracker,
                token_totals=token_totals,
                timeout_sec=120.0,
            )

            if not raw_final:
                raise RuntimeError("Judge agent completed without populating 'final_lead' in session state.")

            result_dict = parse_final_lead_state(raw_final, lead.project_id)

            # Apply hard deterministic guardrails
            guarded_lead = apply_deterministic_guardrails(result_dict, lead)
            final_result = guarded_lead.model_dump()

            if persist_to_db:
                store.save_lead_result(
                    project_id=lead.project_id,
                    status="enriched",
                    signal_tier=lead.signal_tier,
                    buyer_user_id=lead.buyer_user_id,
                    result_payload=final_result,
                )

            # Push to Google Sheet if configured
            if settings.GOOGLE_SHEET_WEBHOOK_URL:
                synced = sync_lead_to_google_sheet(final_result)
                if synced:
                    print(f"   -> [SHEETS] Lead {lead.project_id} synced to Google Sheet")

            print(
                f"[DONE]  Lead {lead.project_id} -> "
                f"Person: {final_result.get('person_full_name') or lead.buyer_share_name} | "
                f"Track: {final_result.get('discovery_track')} | "
                f"Match: {final_result.get('matched_business_name')} | "
                f"Best Outreach: {final_result.get('best_outreach_channel')} ({final_result.get('best_outreach_target')}) | "
                f"Direct Email: {final_result.get('person_direct_email')} | "
                f"Direct Phone: {final_result.get('person_direct_phone')} | "
                f"Qual: {final_result.get('qualification_status')} | "
                f"Confidence: {final_result.get('confidence_score')}%"
            )
            if tracker:
                tracker.record_lead_finished(lead.project_id, status="enriched")
                print(tracker.get_lead_summary(lead.project_id))
            else:
                total_tokens = token_totals[0] + token_totals[1]
                if total_tokens > 0:
                    print(
                        f"   📊 [TOKENS] Lead {lead.project_id} used {total_tokens:,} tokens "
                        f"(Prompt: {token_totals[0]:,} | Output: {token_totals[1]:,})"
                    )
            return final_result

        except Exception as exc:
            err_str = str(exc) or exc.__class__.__name__
            print(f"[ERROR] Lead {lead.project_id} failed: {err_str}")
            if tracker:
                tracker.record_lead_finished(lead.project_id, status="failed")
                print(tracker.get_lead_summary(lead.project_id))
            if persist_to_db:
                store.save_lead_result(
                    project_id=lead.project_id,
                    status="failed",
                    signal_tier=lead.signal_tier,
                    buyer_user_id=lead.buyer_user_id,
                    result_payload={"project_id": lead.project_id, "error": err_str},
                )
            return None


def find_lead_by_id(input_path: Path, target_id: int) -> CleanedLeadInput:
    """Locate a single lead by project_id directly from the raw JSON dump."""
    raw_records: List[Dict[str, Any]] = json.loads(input_path.read_text(encoding="utf-8"))
    for record in raw_records:
        if int(record.get("project_id", -1)) == target_id:
            return normalize_single_lead(record)
    raise ValueError(f"project_id {target_id} not found in {input_path}")


async def run_pipeline(
    input_path: Path,
    single_id: Optional[int] = None,
    limit: Optional[int] = None,
    tier_filter: Optional[str] = None,
    category_filter: Optional[str] = None,
    track_filter: Optional[str] = None,
    reset_skips: bool = False,
    triage_only: bool = False,
    tracker: Optional[PipelineTokenTracker] = None,
) -> PipelineTokenTracker:
    if tracker is None:
        tracker = PipelineTokenTracker()

    store = LeadStateStore()

    if reset_skips:
        cleared = store.clear_low_signal_skips()
        print(f"Cleared {cleared} low-signal skips from SQLite state registry for fresh triage.")

    # Mode 1: Single-lead diagnostic run (--id)
    if single_id is not None:
        lead = find_lead_by_id(input_path, single_id)
        print(f"\n=== Single-Lead Diagnostic (project_id={single_id}) ===")
        print(f"Name:            {lead.buyer_share_name}")
        print(f"Location:        {lead.city_string} ({lead.postcode})")
        print(f"Category:        {lead.project_title}")
        print(f"Signal Tier:     {lead.signal_tier}")
        print(f"Discovery Track: {lead.discovery_track}")
        print(f"Viability Score: {lead.enrichability_score}/100")
        print(f"Email Provider:  {'Consumer (' + str(lead.email_info.consumer_provider) + ')' if lead.email_info.is_consumer_provider else 'Corporate (' + str(lead.email_info.detected_tld) + ')'}")
        print(f"Phone Prefix:    {lead.phone_prefix} ({lead.phone_type})")
        if lead.unmasked_urls:
            print(f"Unmasked URLs:   {lead.unmasked_urls}")
        if lead.attached_images:
            print(f"Attached Images: {len(lead.attached_images)} file(s)")

        if triage_only:
            print("\n[Triage-Only Mode] Full Cleaned Input:")
            print(lead.model_dump_json(indent=2))
            return tracker

        settings.validate()
        session_service = InMemorySessionService()
        discovery_runner = Runner(
            agent=discovery_agent,
            app_name=APP_NAME,
            session_service=session_service,
        )
        judge_runner = Runner(
            agent=judge_agent,
            app_name=APP_NAME,
            session_service=session_service,
        )
        semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_LEADS)
        try:
            result = await enrich_single_lead(
                lead=lead,
                runner=None,
                session_service=session_service,
                store=store,
                semaphore=semaphore,
                tracker=tracker,
                persist_to_db=True,
                discovery_runner=discovery_runner,
                judge_runner=judge_runner,
            )
            if result:
                print("\n--- Final Verified Output ---")
                print(json.dumps(result, indent=2, ensure_ascii=False))
                exported = store.export_enriched_json()
                print(f"\nExported {exported} enriched lead(s) to {settings.OUTPUT_JSON_PATH}")
        finally:
            tracker.print_pipeline_summary()
        return tracker

    # Mode 2: Delta batch run (full or --limit N)
    already_processed = store.get_processed_ids()
    triage = load_and_filter_new_leads(
        input_path=input_path,
        already_processed_ids=already_processed,
    )

    print("\n=== Stage 0 Delta Triage Summary ===")
    print(f"Total raw rows:             {triage['total_raw_rows']}")
    print(f"Unique leads in file:       {triage['unique_in_file']}")
    print(f"In-file duplicates skipped: {triage['in_file_duplicates']}")
    print(f"Already in SQLite skipped:  {triage['already_processed_skipped']}")
    print(f"New low-signal skipped:     {len(triage['low_signal_leads'])}")
    print(f"New actionable leads:       {len(triage['actionable_leads'])}")

    # Record low-signal skips immediately in SQLite
    for skipped in triage["low_signal_leads"]:
        store.save_lead_result(
            project_id=skipped.project_id,
            status="skipped_low_signal",
            signal_tier=skipped.signal_tier,
            buyer_user_id=skipped.buyer_user_id,
            result_payload={
                "project_id": skipped.project_id,
                "buyer_name": skipped.buyer_share_name,
                "lead_category": skipped.project_title,
                "city": skipped.city_string,
                "skip_reason": skipped.skip_reason,
                "discovery_track": "skipped",
                "qualification_status": "unverified_low_signal",
                "is_verified_match": False,
                "confidence_score": 0,
            },
        )

    queue: List[CleanedLeadInput] = triage["actionable_leads"]

    # Optional Track Filter
    if track_filter:
        queue = [l for l in queue if l.discovery_track == track_filter.lower()]
        print(f"Filtered by track '{track_filter}': {len(queue)} leads remaining.")

    # Optional Tier Filter
    if tier_filter:
        queue = [l for l in queue if l.signal_tier == tier_filter.lower()]
        print(f"Filtered by tier '{tier_filter}': {len(queue)} leads remaining.")

    # Optional Category Filter
    if category_filter:
        cat_lower = category_filter.lower()
        if cat_lower in ("web", "web_only"):
            queue = [l for l in queue if (l.project_title or "").lower() in ("web design", "web development")]
        elif cat_lower in ("software", "dev"):
            queue = [l for l in queue if any(k in (l.project_title or "").lower() for k in ("web", "software", "development"))]
        else:
            queue = [l for l in queue if cat_lower in (l.project_title or "").lower()]
        print(f"Filtered by category '{category_filter}': {len(queue)} leads remaining.")

    if triage_only:
        print(f"\n=== Triage-Only Mode: {len(queue)} Actionable Leads ===")
        for idx, l in enumerate(queue[:limit] if limit else queue, 1):
            print(
                f"{idx:3d}. Lead {l.project_id} | Track: {l.discovery_track:20} | "
                f"Tier: {l.signal_tier:6} | Score: {l.enrichability_score:3} | "
                f"Name: {str(l.buyer_share_name):15} | Loc: {str(l.city_string):25} | Cat: {l.project_title}"
            )
        return tracker

    settings.validate()
    session_service = InMemorySessionService()
    discovery_runner = Runner(
        agent=discovery_agent,
        app_name=APP_NAME,
        session_service=session_service,
    )
    judge_runner = Runner(
        agent=judge_agent,
        app_name=APP_NAME,
        session_service=session_service,
    )
    semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_LEADS)

    if limit is not None:
        queue = queue[:limit]
        print(f"\n=== Running Sample Batch (--limit {limit}) ===")
    else:
        print(f"\n=== Running Actionable Queue ({len(queue)} leads) ===")

    try:
        if not queue:
            print("No new actionable leads matching criteria to enrich.")
        else:
            tasks = [
                enrich_single_lead(
                    lead=lead,
                    runner=None,
                    session_service=session_service,
                    store=store,
                    semaphore=semaphore,
                    tracker=tracker,
                    persist_to_db=True,
                    discovery_runner=discovery_runner,
                    judge_runner=judge_runner,
                )
                for lead in queue
            ]
            await asyncio.gather(*tasks)

        exported_count = store.export_enriched_json()
        stats = store.get_summary_stats()
        print("\n=== Run Complete ===")
        print(f"SQLite Registry Stats: {stats}")
        print(f"Exported {exported_count} enriched lead(s) to: {settings.OUTPUT_JSON_PATH}")
    finally:
        tracker.print_pipeline_summary()

    return tracker


def main() -> None:
    parser = argparse.ArgumentParser(description="Agentic Bark Lead Enrichment Pipeline")
    parser.add_argument(
        "--id",
        type=int,
        default=None,
        help="Run a single specific project_id (bypasses skip filter for testing)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process only the first N new actionable leads",
    )
    parser.add_argument(
        "--tier",
        type=str,
        default=None,
        help="Filter actionable leads by signal tier (e.g. 'high' or 'medium')",
    )
    parser.add_argument(
        "--category",
        type=str,
        default=None,
        help="Filter actionable leads by category (e.g. 'web', 'software', or 'all')",
    )
    parser.add_argument(
        "--track",
        type=str,
        default=None,
        choices=["established_business", "pre_launch_founder", "skipped"],
        help="Filter actionable leads by discovery track ('established_business' or 'pre_launch_founder')",
    )
    parser.add_argument(
        "--triage-only",
        action="store_true",
        help="Print deterministic triage and track classification for leads without running API calls",
    )
    parser.add_argument(
        "--reset-skips",
        action="store_true",
        help="Clear previously skipped leads from SQLite to allow re-evaluating with upgraded parser",
    )
    parser.add_argument(
        "--sync-sheets",
        action="store_true",
        help="Sync all existing verified/enriched leads from enriched_leads.json directly to Google Sheets",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=settings.RAW_INPUT_PATH,
        help="Path to raw scraped JSON file",
    )
    args = parser.parse_args()

    if args.sync_sheets:
        if not settings.OUTPUT_JSON_PATH.exists():
            print(f"No enriched leads file found at {settings.OUTPUT_JSON_PATH}")
            return
        with open(settings.OUTPUT_JSON_PATH, "r", encoding="utf-8") as f:
            leads = json.load(f)
        verified_leads = [l for l in leads if l.get("is_verified_match")]
        print(f"\n=== Syncing {len(verified_leads)} Verified Leads to Google Sheets ===")
        synced_count = bulk_sync_leads_to_google_sheet(verified_leads)
        print(f"Successfully synced {synced_count}/{len(verified_leads)} leads to Google Sheets.")
        return

    asyncio.run(
        run_pipeline(
            input_path=args.input,
            single_id=args.id,
            limit=args.limit,
            tier_filter=args.tier,
            category_filter=args.category,
            track_filter=args.track,
            reset_skips=args.reset_skips,
            triage_only=args.triage_only,
        )
    )


if __name__ == "__main__":
    main()
