from datetime import datetime
import os
from typing import Any, Dict, List
import requests
from config import settings


DEFAULT_NTFY_TOPIC = "bark-leads-siren-9d4e2a7f1c8b3065"


def get_webhook_url() -> str:
    url = settings.GOOGLE_SHEET_WEBHOOK_URL or os.getenv("GOOGLE_SHEET_WEBHOOK_URL", "")
    return url.strip()


def get_ntfy_topic() -> str:
    topic = os.getenv("NTFY_TOPIC", "") or DEFAULT_NTFY_TOPIC
    return topic.strip()


def broadcast_lead_siren(
    matched_business: str,
    city: str = "",
    lead_category: str = "",
    timeout: float = 8.0,
) -> bool:
    """Send a high-priority ntfy siren broadcast for all listening team computers."""
    topic = get_ntfy_topic()
    if not topic:
        return False

    parts = [p for p in (matched_business, city) if p]
    summary = " - ".join(parts) if parts else "New verified Bark lead added to Google Sheet"
    if lead_category:
        summary = f"{summary} ({lead_category})"

    try:
        resp = requests.post(
            "https://ntfy.sh",
            json={
                "topic": topic,
                "title": "NEW BARK LEAD",
                "message": summary,
                "priority": 5,
                "tags": ["rotating_light"],
            },
            timeout=timeout,
        )
        return 200 <= resp.status_code < 300
    except Exception as exc:
        print(f"[SIREN BROADCAST ERROR] {exc}")
        return False


def get_clean_matched_business(lead: Dict[str, Any]) -> str:
    """Return the cleaned matched business name, or empty string if null/missing."""
    raw = lead.get("matched_business_name")
    if raw is None:
        return ""
    cleaned = str(raw).strip()
    if cleaned.lower() in ("", "none", "null", "n/a"):
        return ""
    return cleaned


def sync_lead_to_google_sheet(lead: Dict[str, Any], timeout: float = 15.0) -> bool:
    """
    Push an enriched lead's data directly to the Google Sheet via the Apps Script Webhook.
    Skips leads without a matched business name.
    Returns True if successfully received and recorded in the sheet.
    """
    webhook_url = get_webhook_url()
    if not webhook_url:
        return False

    matched_business = get_clean_matched_business(lead)
    if not matched_business:
        return False

    # Format directors cleanly
    directors = lead.get("active_directors") or []
    if isinstance(directors, list):
        directors_clean = [d.get("name", str(d)) if isinstance(d, dict) else str(d) for d in directors]
    else:
        directors_clean = [str(directors)]

    # Prioritize individual person over generic company details
    person_name = lead.get("person_full_name")
    buyer_raw = lead.get("buyer_name") or ""
    job_title = lead.get("person_job_title")

    if person_name and person_name.lower() not in buyer_raw.lower():
        buyer_display = f"{person_name} ({buyer_raw})" if buyer_raw else person_name
    else:
        buyer_display = person_name or buyer_raw

    if job_title and job_title.lower() not in buyer_display.lower():
        buyer_display = f"{buyer_display} - {job_title}"

    primary_email = (
        lead.get("person_direct_email")
        or lead.get("discovered_email")
        or lead.get("company_general_email")
        or ""
    )
    # Never sync masked email with * or • to sheets
    if any(c in primary_email for c in ("*", "•")):
        primary_email = ""

    primary_phone = (
        lead.get("person_direct_phone")
        or lead.get("discovered_phone")
        or lead.get("company_general_phone")
        or ""
    )
    if any(c in primary_phone for c in ("*", "•")):
        primary_phone = ""

    primary_linkedin = lead.get("person_linkedin_url") or lead.get("linkedin_profile") or ""

    # Extract separate socials
    instagram = lead.get("instagram_profile") or ""
    other_profiles = lead.get("other_profiles") or []
    facebook = ""
    remaining_others = []
    for url in other_profiles:
        if isinstance(url, str):
            if "facebook.com" in url.lower() and not facebook:
                facebook = url
            elif "instagram.com" in url.lower() and not instagram:
                instagram = url
            else:
                remaining_others.append(url)

    # Client description
    client_description = lead.get("full_description") or lead.get("project_detail") or ""

    # Current timestamp
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    payload = {
        "timestamp": now_str,
        "person_and_role": buyer_display,
        "matched_business_name": matched_business,
        "primary_email": primary_email,
        "primary_phone": primary_phone,
        "client_description": client_description,
        "lead_category": lead.get("lead_category") or "",
        "budget": lead.get("budget") or "",
        "city": lead.get("city") or "",
        "official_website": lead.get("official_website") or "",
        "linkedin_url": primary_linkedin,
        "instagram_url": instagram,
        "facebook_url": facebook,
        "other_socials": ", ".join(remaining_others),
        "confidence_score": lead.get("confidence_score"),
        "qualification_status": lead.get("qualification_status") or "",
        "discovery_track": lead.get("discovery_track") or "established_business",
        "person_match_verified": lead.get("person_match_verified", False),
        "best_outreach_channel": lead.get("best_outreach_channel") or "bark_only",
        "best_outreach_target": lead.get("best_outreach_target") or "",
        "reasoning": lead.get("reasoning") or "",
        "project_id": lead.get("project_id"),
    }

    try:
        resp = requests.post(webhook_url, json=payload, timeout=timeout, allow_redirects=True)
        if resp.status_code == 200:
            siren_sent = False
            try:
                resp_json = resp.json()
                if isinstance(resp_json, dict):
                    if resp_json.get("status") == "skipped":
                        return False
                    siren_sent = bool(resp_json.get("siren_sent"))
            except ValueError:
                pass

            if not siren_sent:
                broadcast_lead_siren(
                    matched_business=matched_business,
                    city=payload["city"],
                    lead_category=payload["lead_category"],
                )
            return True
        print(f"[GOOGLE SHEETS ERROR] Status: {resp.status_code}, response: {resp.text[:150]}")
        return False
    except Exception as exc:
        print(f"[GOOGLE SHEETS ERROR] Exception while syncing lead {lead.get('project_id')}: {exc}")
        return False


def bulk_sync_leads_to_google_sheet(leads: List[Dict[str, Any]]) -> int:
    """Sync multiple leads sequentially to Google Sheets."""
    success_count = 0
    for lead in leads:
        if sync_lead_to_google_sheet(lead):
            success_count += 1
    return success_count
