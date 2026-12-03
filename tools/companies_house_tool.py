import os
import re
from typing import Any, Dict, List, Optional
import requests
from config import settings

CH_BASE_URL = "https://api.company-information.service.gov.uk"


def _get_api_key() -> str:
    key = settings.COMPANIES_HOUSE_API_KEY or os.getenv("COMPANIES_HOUSE_API_KEY", "")
    return key.strip()


def _matches_location(address: str, location_hint: Optional[str]) -> bool:
    """Token-based location/postcode matching against a Companies House address."""
    if not address or not location_hint:
        return False
    addr_lower = address.lower()
    tokens = [t.strip(",") for t in re.split(r"[\s,]+", location_hint.lower()) if len(t.strip(",")) >= 2]
    return any(tok in addr_lower for tok in tokens)


def search_companies_house(query: str, location_hint: str = "") -> Dict[str, Any]:
    """Search UK Companies House for registered companies matching query and location_hint."""
    api_key = _get_api_key()
    if not api_key:
        return {
            "status": "error",
            "message": "COMPANIES_HOUSE_API_KEY is not configured.",
            "companies": [],
        }

    clean_query = query.strip()
    if not clean_query:
        return {"status": "error", "message": "Search query cannot be empty.", "companies": []}

    effective_max = 4

    try:
        url = f"{CH_BASE_URL}/search/companies"
        resp = requests.get(
            url,
            params={"q": clean_query, "items_per_page": 10},
            auth=(api_key, ""),
            timeout=8.0,
        )

        if resp.status_code != 200:
            return {
                "status": "error",
                "status_code": resp.status_code,
                "message": f"Companies House API returned error: {resp.text[:200]}",
                "companies": [],
            }

        data = resp.json()
        items = data.get("items", [])
        clean_companies: List[Dict[str, Any]] = []

        for item in items:
            title = item.get("title", "")
            company_num = item.get("company_number", "")
            status = item.get("company_status", "")
            addr_snippet = item.get("address_snippet", "")
            is_loc_match = _matches_location(addr_snippet, location_hint)

            entry: Dict[str, Any] = {
                "company_name": title,
                "company_number": company_num,
                "address": addr_snippet,
                "registry_url": f"https://find-and-update.company-information.service.gov.uk/company/{company_num}",
            }
            if status and status != "active":
                entry["status"] = status
            if is_loc_match:
                entry["loc_match"] = True

            clean_companies.append(entry)

        # Sort: active first, then location match
        clean_companies.sort(
            key=lambda c: (c.get("status", "active") == "active", bool(c.get("loc_match"))),
            reverse=True,
        )

        # If we have location matches, don't bloat context with distant cities
        loc_matched = [c for c in clean_companies if c.get("loc_match")]
        selected = loc_matched[:effective_max] if loc_matched else clean_companies[:effective_max]

        # For the top 2 active selected matches, fetch active director names concisely
        for comp in selected[:2]:
            if comp.get("status", "active") == "active" and comp["company_number"]:
                try:
                    officers_resp = requests.get(
                        f"{CH_BASE_URL}/company/{comp['company_number']}/officers",
                        params={"items_per_page": 5},
                        auth=(api_key, ""),
                        timeout=5.0,
                    )
                    if officers_resp.status_code == 200:
                        officers_data = officers_resp.json()
                        directors = []
                        seen_names = set()
                        for off in officers_data.get("items", []):
                            if "resigned_on" not in off:
                                name = off.get("name")
                                role = off.get("officer_role", "director")
                                if name and name not in seen_names:
                                    seen_names.add(name)
                                    directors.append(f"{name} ({role})")
                        if directors:
                            comp["active_directors"] = directors
                except Exception:
                    pass

        return {"companies": selected}

    except Exception as exc:
        return {
            "status": "error",
            "message": str(exc),
            "companies": [],
        }


def search_company_officers(officer_name: str, location_hint: str = "") -> Dict[str, Any]:
    """Search UK Companies House for directors/officers by name and location_hint."""
    api_key = _get_api_key()
    if not api_key:
        return {
            "status": "error",
            "message": "COMPANIES_HOUSE_API_KEY is not configured.",
            "officers": [],
        }

    clean_name = officer_name.strip()
    if not clean_name:
        return {"status": "error", "message": "Officer name cannot be empty.", "officers": []}

    effective_max = 4

    try:
        url = f"{CH_BASE_URL}/search/officers"
        resp = requests.get(
            url,
            params={"q": clean_name, "items_per_page": 8},
            auth=(api_key, ""),
            timeout=8.0,
        )

        if resp.status_code != 200:
            return {
                "status": "error",
                "status_code": resp.status_code,
                "message": f"Companies House API returned error: {resp.text[:200]}",
                "officers": [],
            }

        data = resp.json()
        items = data.get("items", [])
        clean_officers: List[Dict[str, Any]] = []

        for item in items:
            title = item.get("title", "")
            addr_snippet = item.get("address_snippet", "")
            appt_count = item.get("appointment_count", 0)
            self_link = item.get("links", {}).get("self", "")
            is_loc_match = _matches_location(addr_snippet, location_hint)

            officer_entry: Dict[str, Any] = {
                "officer_name": title,
                "address": addr_snippet,
                "profile_url": f"https://find-and-update.company-information.service.gov.uk{self_link}",
                "_sort_key": (is_loc_match, appt_count),
            }
            if is_loc_match:
                officer_entry["loc_match"] = True

            # Fetch company appointments for location matches or top 2 candidates
            if self_link and (is_loc_match or len(clean_officers) < 2):
                try:
                    appt_resp = requests.get(
                        f"{CH_BASE_URL}{self_link}",
                        params={"items_per_page": 5},
                        auth=(api_key, ""),
                        timeout=5.0,
                    )
                    if appt_resp.status_code == 200:
                        appt_data = appt_resp.json()
                        comp_list = []
                        for appt in appt_data.get("items", []):
                            app_comp = appt.get("appointed_to", {})
                            c_name = app_comp.get("company_name")
                            c_num = app_comp.get("company_number")
                            c_status = app_comp.get("company_status")
                            if c_name and not appt.get("resigned_on"):
                                comp_list.append(f"{c_name} (#{c_num}, {c_status}, {appt.get('officer_role')})")
                        if comp_list:
                            officer_entry["companies"] = comp_list
                except Exception:
                    pass

            clean_officers.append(officer_entry)

        clean_officers.sort(key=lambda o: o["_sort_key"], reverse=True)
        for o in clean_officers:
            o.pop("_sort_key", None)

        loc_matched = [o for o in clean_officers if o.get("loc_match")]
        selected = loc_matched[:effective_max] if loc_matched else clean_officers[:effective_max]

        return {"officers": selected}

    except Exception as exc:
        return {
            "status": "error",
            "message": str(exc),
            "officers": [],
        }
