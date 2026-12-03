import re
from typing import Any, Dict, Optional

from google.adk.agents import LlmAgent
from google.genai import types

from config import settings
from tools.companies_house_tool import search_companies_house, search_company_officers
from tools.search_tool import crawl_contact_pages, tavily_extract_pages, tavily_web_search

DISCOVERY_INSTRUCTION = """
You are a unified OSINT Web, Corporate & Social Researcher. Identify the real-world business or founder behind the lead and find direct personal contacts (email, mobile, LinkedIn/social).

### Investigation Rules (STRICT 2-STEP SEARCH BUDGET):
1. **Turn 1 — Parallel Initial Sweep (2–3 tools together):**
   - Run 2–3 high-signal calls in parallel in Turn 1: `tavily_web_search` (niche/brand + city/postcode + first name) + `search_companies_house` (if UK). Never search by the requested Bark service ("Web Design", "Logo Design").
   - Avoid city-as-surname collisions (e.g. "Kenneth Stanley", "Bob Stone"): keep quotes/niche keywords between name and town.
   - **Non-UK leads:** NEVER call `search_companies_house` or `search_company_officers`.
   - **Pre-Launch / Budget < £1,000:** Include a `site:linkedin.com/in` or Facebook/Instagram search for `<buyer_name> <profession> <city>`.
   - **Domain Mask / Unmasked URL:** Prioritize `site:<tld>` or the exact unmasked domain (always include at least one keyword alongside `site:`).

2. **Turn 2 — Targeted Contact Crawl / Follow-up (1–2 tools max):**
   - Only crawl a website if it plausibly matches the lead's country.
   - If an official website was found, call `crawl_contact_pages` ONCE (it extracts `/contact`, `/about`, `/privacy-policy`). If it is coming-soon/empty or has no contacts, do NOT crawl it again.
   - Do NOT repeat queries already searched or treat directories (`locrating.com`, `daynurseries.co.uk`) as contact sources.

3. **Concise Report (<250 words):**
   - Separate **Person Direct** (Full Name, Title, Direct Email, `07xxx` Mobile, LinkedIn/Social URL) vs **Company General** (Entity Name, Company #, Website, Address, Role Email `info@`/`hello@`, Switchboard).
   - Report verified facts and exact Source URLs only.
"""


def _enforce_discovery_budget_before_model(callback_context: Any, llm_request: Any) -> Optional[Any]:
    """Hard-cap discovery_agent at max 3 LLM turns (2 tool turns + 1 forced final summary turn)."""
    turns = int(callback_context.state.get("_disc_turns", 0)) + 1
    callback_context.state["_disc_turns"] = turns
    tool_calls = int(callback_context.state.get("_disc_tool_calls", 0))

    if turns >= 3 or tool_calls >= 5:
        if llm_request.config is None:
            llm_request.config = types.GenerateContentConfig()
        llm_request.config.tool_config = types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(mode="NONE")
        )
        llm_request.contents.append(
            types.Content(
                role="user",
                parts=[types.Part(text="Tool budget complete. Output your concise <250-word intelligence report now from the gathered evidence.")],
            )
        )
    return None


def _dedup_and_cap_before_tool(tool: Any, args: Dict[str, Any], tool_context: Any) -> Optional[Dict[str, Any]]:
    """Prevent duplicate searches/crawls and enforce a strict max 5 tool-call cap per lead."""
    tool_name = getattr(tool, "name", str(tool))
    calls = int(tool_context.state.get("_disc_tool_calls", 0))
    if calls >= 5:
        return {"skipped": "Tool call budget (5) reached. Finalize your report now."}

    if tool_name == "tavily_web_search":
        q_norm = re.sub(r"\s+", " ", (args.get("query") or "").strip().lower())
        seen_q = list(tool_context.state.get("_seen_queries", []))
        if q_norm in seen_q:
            return {"skipped": "Duplicate query already searched. Use earlier results."}
        seen_q.append(q_norm)
        tool_context.state["_seen_queries"] = seen_q

    elif tool_name == "crawl_contact_pages":
        dom = re.sub(r"^https?://(?:www\.)?", "", (args.get("domain_or_website") or "").strip().lower()).split("/")[0]
        seen_domains = list(tool_context.state.get("_seen_domains", []))
        if dom and dom in seen_domains:
            return {"skipped": f"Already crawled {dom}. Do not crawl again."}
        if dom:
            seen_domains.append(dom)
            tool_context.state["_seen_domains"] = seen_domains

    elif tool_name == "tavily_extract_pages":
        raw_urls = args.get("urls") or []
        seen_domains = list(tool_context.state.get("_seen_domains", []))
        seen_urls = list(tool_context.state.get("_seen_urls", []))
        new_urls = []
        for u in raw_urls:
            u_norm = re.sub(r"^https?://(?:www\.)?", "", str(u).strip().lower()).rstrip("/")
            u_dom = u_norm.split("/")[0]
            if u_norm in seen_urls or (u_dom in seen_domains and any(p in u_norm for p in ("/contact", "/about", "/privacy"))):
                continue
            new_urls.append(u)
            seen_urls.append(u_norm)
        if not new_urls:
            return {"skipped": "Pages/domain already crawled. Finalize your report now."}
        args["urls"] = new_urls
        tool_context.state["_seen_urls"] = seen_urls

    tool_context.state["_disc_tool_calls"] = calls + 1
    return None


discovery_agent = LlmAgent(
    name="discovery_agent",
    model=settings.DISCOVERY_MODEL,
    description="Discovers official companies via Companies House, websites, owner records, social profiles, and extracts contact pages.",
    instruction=DISCOVERY_INSTRUCTION,
    tools=[
        tavily_web_search,
        tavily_extract_pages,
        crawl_contact_pages,
        search_companies_house,
        search_company_officers,
    ],
    before_model_callback=_enforce_discovery_budget_before_model,
    before_tool_callback=_dedup_and_cap_before_tool,
    output_key="discovery_findings",
)

# Backwards-compatible alias if referenced externally
parallel_discovery_agent = discovery_agent
