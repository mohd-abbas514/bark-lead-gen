import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from tavily import TavilyClient

from config import settings

load_dotenv()

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
# Matches both UK numbers (landlines 01/02, London 020, mobiles 07, +44) and US numbers (+1/NANP)
PHONE_REGEX = re.compile(
    r"""(?:
        (?:\+44\s?\(?0\)?\s?|\(?0\)?)(?:1\d{2,4}|2\d|3\d{2}|7\d{3}|8\d{2,3})[\s.-]?\d{3,4}[\s.-]?\d{3,4}
        |
        (?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}
    )""",
    re.VERBOSE,
)


def _get_tavily_client() -> TavilyClient:
    api_key = settings.TAVILY_API_KEY or os.getenv("TAVILY_API_KEY")
    if not api_key:
        raise ValueError("TAVILY_API_KEY is missing from environment variables.")
    return TavilyClient(api_key=api_key)


def assign_source_type(url: str) -> str:
    """Deterministically categorize a source URL into a standard source_type."""
    if not url:
        return "news_or_other"
    u_lower = url.lower()
    domain = urlparse(u_lower).netloc or u_lower

    if "linkedin.com" in domain:
        return "linkedin"
    if "facebook.com" in domain:
        return "facebook"
    if "instagram.com" in domain:
        return "instagram"
    if "company-information.service.gov.uk" in domain or "companieshouse.gov.uk" in domain:
        return "companies_house"
    if "charitycommission.gov.uk" in domain:
        return "charity_commission"
    if any(d in domain for d in (
        "yell.com", "checkatrade.com", "houzz.co.uk", "trustpilot.com",
        "yelp.com", "yelp.co.uk", "bark.com", "thomsonlocal.com",
        "locrating.com", "daynurseries.co.uk", "schoolparrot.co.uk", "aboutearlyyears.co.uk",
    )):
        return "directory"
    if any(p in u_lower for p in ("/contact", "/contact-us", "/reach-us", "/get-in-touch", "/privacy-policy", "/terms")):
        return "contact_page"
    return "official_website"


def clean_phone_number(raw_phone: Optional[str]) -> str:
    """Normalize phone string into clean comparable digit string."""
    if not raw_phone:
        return ""
    cleaned = str(raw_phone).strip()
    cleaned = re.sub(r"^\+44\s*", "0", cleaned)
    cleaned = re.sub(r"^0044\s*", "0", cleaned)
    if re.match(r"^7\d", cleaned):
        cleaned = "0" + cleaned
    digits = re.sub(r"\D", "", cleaned)
    return digits


def verify_phone_against_prefix(candidate_phone: Optional[str], expected_prefix: Optional[str]) -> bool:
    """
    Deterministically check if discovered phone matches buyer's phone prefix.
    Prevents assigning a 075 mobile when buyer's phone starts with 077.
    """
    if not candidate_phone or not expected_prefix:
        return True

    cand_digits = clean_phone_number(candidate_phone)
    exp_prefix_clean = re.sub(r"\D", "", expected_prefix)

    if not cand_digits or not exp_prefix_clean:
        return True

    # If prefix is mobile (e.g. 077)
    if exp_prefix_clean.startswith("07"):
        # Match at least 3 digits of prefix (e.g. 077 vs 075)
        prefix_len = min(len(exp_prefix_clean), 3)
        return cand_digits[:prefix_len] == exp_prefix_clean[:prefix_len]

    # If prefix is landline (e.g. 015, 01563, 01493)
    if exp_prefix_clean.startswith("01") or exp_prefix_clean.startswith("02"):
        prefix_len = min(len(exp_prefix_clean), len(cand_digits))
        return cand_digits.startswith(exp_prefix_clean[:prefix_len])

    return cand_digits.startswith(exp_prefix_clean)


def verify_email_against_mask(candidate_email: Optional[str], masked_email: Optional[str]) -> bool:
    """
    Deterministically check if a discovered email matches a Bark masked email (e.g. t********9@a*l.com).
    Rejects masked candidates and enforces exact length and characters on both local-part and domain.
    """
    if not candidate_email or not masked_email:
        return False
    if "@" not in candidate_email or "@" not in masked_email:
        return False

    cand = candidate_email.strip().lower()
    mask = masked_email.strip().lower()

    # Reject candidate email if it contains mask characters!
    if any(c in cand for c in ("*", "•")):
        return False

    cand_user, cand_dom = cand.split("@", 1)
    mask_user, mask_dom = mask.split("@", 1)

    # 1. Local-part verification
    if len(cand_user) != len(mask_user):
        return False
    for c_char, m_char in zip(cand_user, mask_user):
        if m_char not in ("*", "•") and c_char != m_char:
            return False

    # 2. Domain verification (Bark splits on final dot)
    if "." not in cand_dom or "." not in mask_dom:
        return False

    cand_prefix, cand_tld = cand_dom.rsplit(".", 1)
    mask_prefix, mask_tld = mask_dom.rsplit(".", 1)

    if cand_tld != mask_tld:
        return False
    if len(cand_prefix) != len(mask_prefix):
        return False
    for c_char, m_char in zip(cand_prefix, mask_prefix):
        if m_char not in ("*", "•") and c_char != m_char:
            return False

    return True


def verify_domain_against_mask(candidate_domain: Optional[str], masked_email: Optional[str]) -> bool:
    """
    Deterministically check if an official website domain satisfies a corporate email mask.
    e.g. https://www.envisage-planning.co.uk matches s****e@e******************o.uk
    e.g. https://www.exampledecking.uk matches a******s@e************s.uk
    Supports both raw final-dot mask verification and multi-part TLD (.co.uk, .org.uk) normalization.
    """
    if not candidate_domain or not masked_email or "@" not in masked_email:
        return False

    dom = candidate_domain.strip().lower()
    dom = re.sub(r"^https?://", "", dom)
    dom = re.sub(r"^www\d*\.", "", dom)
    dom = dom.split("/")[0].split("?")[0].split("#")[0].strip()

    if "." not in dom:
        return False

    _, mask_dom = masked_email.strip().lower().split("@", 1)
    if "." not in mask_dom:
        return False

    # Check 1: Raw final-dot comparison (Bark standard behavior)
    cand_prefix, cand_tld = dom.rsplit(".", 1)
    mask_prefix, mask_tld = mask_dom.rsplit(".", 1)

    if cand_tld == mask_tld and len(cand_prefix) == len(mask_prefix):
        matched = True
        for c_char, m_char in zip(cand_prefix, mask_prefix):
            if m_char not in ("*", "•") and c_char != m_char:
                matched = False
                break
        if matched:
            return True

    # Check 2: Multi-part TLD fallback for UK domains (.co.uk, .org.uk, .ac.uk, .gov.uk)
    for multi_suffix in (".co.uk", ".org.uk", ".ac.uk", ".gov.uk", ".net.uk"):
        if dom.endswith(multi_suffix) and mask_dom.endswith(".uk"):
            root_cand = dom[:-len(multi_suffix)]
            mask_pre = mask_dom[:-3]
            if multi_suffix == ".co.uk" and mask_pre.endswith("o") and len(mask_pre) > 3:
                expected_len = len(mask_pre) - 3
                if len(root_cand) == expected_len and root_cand[0] == mask_pre[0]:
                    return True
            elif multi_suffix == ".org.uk" and mask_pre.endswith("g") and len(mask_pre) > 4:
                expected_len = len(mask_pre) - 4
                if len(root_cand) == expected_len and root_cand[0] == mask_pre[0]:
                    return True
            elif multi_suffix == ".ac.uk" and mask_pre.endswith("c") and len(mask_pre) > 3:
                expected_len = len(mask_pre) - 3
                if len(root_cand) == expected_len and root_cand[0] == mask_pre[0]:
                    return True

    return False


def distill_search_snippet(raw_snippet: str, max_chars: int = 400) -> str:
    """Condense raw search snippet to clean, dense text without losing key information."""
    if not raw_snippet:
        return ""
    text = re.sub(r"\s+", " ", raw_snippet).strip()
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    last_space = truncated.rfind(" ")
    if last_space > int(max_chars * 0.7):
        truncated = truncated[:last_space]
    return truncated + "..."


def distill_extracted_page(raw_text: str, max_chars: int = 1500) -> str:
    """
    Distill scraped page content (contact/about/privacy-policy) down to high-signal
    contact and entity anchors, stripping cookie notices, site navigation, and legal disclaimers.
    """
    if not raw_text:
        return ""

    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", raw_text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\r\n|\r", "\n", text)
    text = re.sub(r"\n{2,}", "\n\n", text)

    bp_regex = re.compile(
        r"cookie[s]?\s*(policy|preferences|settings|consent)|"
        r"accept\s*(all\s*)?cookies|"
        r"we\s*use\s*cookies|"
        r"by\s*continuing\s*to\s*use\s*this\s*site|"
        r"all\s*rights\s*reserved|"
        r"built\s*with\s*(wordpress|squarespace|wix|shopify)|"
        r"skip\s*to\s*(content|navigation|main)|"
        r"terms\s*and\s*conditions|"
        r"privacy\s*policy\s*last\s*updated",
        re.IGNORECASE,
    )

    signal_regex = re.compile(
        r"(email|phone|tel|mobile|call|address|office|postcode|street|road|avenue|lane|suite|studio|unit|floor|"
        r"director|founder|owner|partner|principal|practitioner|team|consultant|planner|"
        r"registered|company\s*number|co\.\s*no|vat|charity|ltd|limited|llp|incorporated|"
        r"contact|get\s*in\s*touch|enquir|about\s*us|who\s*we\s*are|welcome|"
        r"@[a-z0-9.-]+\.[a-z]{2,}|(?:0\d{2,4}|\+44)\s*\d{3,4})",
        re.IGNORECASE,
    )

    raw_paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    high_signal = []
    general = []

    for raw_p in raw_paragraphs:
        p_lines = [
            ln.strip() for ln in raw_p.splitlines()
            if ln.strip() and not bp_regex.search(ln)
        ]
        if not p_lines:
            continue
        p = "\n".join(p_lines)

        if p.count("|") >= 3 or (p.count("\n-") >= 4 and not signal_regex.search(p)):
            continue

        if signal_regex.search(p):
            high_signal.append(p)
        else:
            general.append(p)

    combined = []
    curr_len = 0

    if general and len(general[0]) < 350:
        combined.append(general[0])
        curr_len += len(general[0])

    for p in high_signal:
        p_clean = re.sub(r"\s+", " ", p).strip()
        if curr_len + len(p_clean) + 2 <= max_chars:
            combined.append(p_clean)
            curr_len += len(p_clean) + 2
        else:
            remaining = max_chars - curr_len - 3
            if remaining > 100:
                combined.append(p_clean[:remaining] + "...")
            break

    if not combined:
        return text[:max_chars].strip()

    return "\n\n".join(combined)


def _normalize_dedup_url(url: str) -> str:
    """Normalize URL for duplicate result filtering (e.g. uk.linkedin.com vs linkedin.com)."""
    u = re.sub(r"^https?://(?:www\.|[a-z]{2}\.)?", "", url.strip().lower())
    return u.rstrip("/")


def tavily_web_search(query: str) -> dict:
    """Search the web and extract unmasked emails and phone numbers from snippets."""
    try:
        clean_query = (query or "").strip()
        non_op_tokens = [t for t in clean_query.split() if not t.lower().startswith("site:")]
        if clean_query and not non_op_tokens:
            clean_query = f"{clean_query} contact OR about OR owner"

        client = _get_tavily_client()
        response = client.search(
            query=clean_query,
            search_depth="advanced",
            max_results=4,
        )

        cleaned_results = []
        seen_urls = set()
        for item in response.get("results", []):
            raw_url = item.get("url", "")
            if not raw_url:
                continue
            # Filter out meta-aggregator / Tavily internal knowledge URLs
            if "tavily.com/knowledge" in raw_url.lower():
                continue
            norm_url = _normalize_dedup_url(raw_url)
            if norm_url in seen_urls:
                continue
            seen_urls.add(norm_url)

            raw_content = item.get("content", "") or ""
            # Filter out masked emails from raw text before returning
            found_emails = sorted(
                e for e in set(EMAIL_REGEX.findall(raw_content))
                if not any(c in e for c in ("*", "•"))
            )
            found_phones = sorted(set(PHONE_REGEX.findall(raw_content)))

            entry: Dict[str, Any] = {
                "title": item.get("title", ""),
                "url": raw_url,
                "snippet": distill_search_snippet(raw_content, max_chars=280),
                "type": assign_source_type(raw_url),
            }
            if found_emails:
                entry["emails"] = found_emails
            if found_phones:
                entry["phones"] = found_phones

            cleaned_results.append(entry)

        return {"results": cleaned_results}
    except Exception as exc:
        return {
            "status": "error",
            "message": str(exc),
            "results": [],
        }


def _tavily_extract_impl(urls: List[str], focus_query: Optional[str] = None) -> dict:
    try:
        client = _get_tavily_client()
        target_urls = [
            u for u in urls
            if u and "facebook.com" not in u.lower() and "tavily.com" not in u.lower()
        ][:3]
        if not target_urls:
            return {
                "status": "skipped",
                "message": "Skipped login-walled or meta URLs.",
                "pages": [],
            }

        response = client.extract(
            urls=target_urls,
            query=focus_query,
            extract_depth="basic",
        )
        pages = []
        for item in response.get("results", []):
            raw_url = item.get("url", "")
            raw_text = item.get("raw_content") or ""
            found_emails = sorted(
                e for e in set(EMAIL_REGEX.findall(raw_text))
                if not any(c in e for c in ("*", "•"))
            )
            found_phones = sorted(set(PHONE_REGEX.findall(raw_text)))
            distilled_text = distill_extracted_page(raw_text, max_chars=1200)

            page_entry: Dict[str, Any] = {
                "url": raw_url,
                "text": distilled_text,
                "type": assign_source_type(raw_url),
            }
            if found_emails:
                page_entry["emails"] = found_emails
            if found_phones:
                page_entry["phones"] = found_phones

            pages.append(page_entry)
        return {"pages": pages}
    except Exception as exc:
        return {"status": "error", "message": str(exc), "pages": []}


def tavily_extract_pages(urls: List[str]) -> dict:
    """Extract distilled text, emails, and phones from up to 3 public URLs."""
    return _tavily_extract_impl(urls)


def crawl_contact_pages(domain_or_website: str) -> dict:
    """Inspect a website's /contact, /about, and /privacy-policy pages for emails, phones, and addresses."""
    if not domain_or_website:
        return {"status": "error", "message": "Domain or website required", "pages": []}

    base = domain_or_website.strip()
    if not base.startswith("http"):
        base = f"https://{base}"
    base = base.rstrip("/")

    contact_candidates = [
        f"{base}/contact",
        f"{base}/about",
        f"{base}/privacy-policy",
    ]
    return _tavily_extract_impl(contact_candidates, focus_query="contact email phone address director")
