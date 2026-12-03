import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import settings
from schemas.lead_schema import CleanedLeadInput, EmailMaskInfo

# Map of Bark masked domain signatures to known consumer/ISP provider domains
# Key: (first_char, last_char, total_name_length, last_tld) -> provider_domain
CONSUMER_DOMAINS_MAP: Dict[Tuple[str, str, int, str], str] = {
    # .com global
    ("g", "l", 5, "com"): "gmail.com",
    ("y", "o", 5, "com"): "yahoo.com",
    ("i", "d", 6, "com"): "icloud.com",
    ("a", "l", 3, "com"): "aol.com",
    ("h", "l", 7, "com"): "hotmail.com",
    ("o", "k", 7, "com"): "outlook.com",
    ("m", "n", 3, "com"): "msn.com",
    ("l", "e", 4, "com"): "live.com",
    ("m", "e", 2, "com"): "me.com",
    ("m", "c", 3, "com"): "mac.com",
    ("m", "l", 4, "com"): "mail.com",
    ("p", "l", 10, "com"): "protonmail.com",
    ("b", "t", 10, "com"): "btinternet.com",
    ("g", "l", 10, "com"): "googlemail.com",
    ("z", "o", 4, "com"): "zoho.com",
    ("y", "x", 6, "com"): "yandex.com",
    ("g", "x", 3, "com"): "gmx.com",
    # UK consumer & ISPs
    ("h", "o", 10, "uk"): "hotmail.co.uk",
    ("y", "o", 8, "uk"): "yahoo.co.uk",
    ("l", "o", 7, "uk"): "live.co.uk",
    ("a", "o", 6, "uk"): "aol.co.uk",
    ("g", "o", 13, "uk"): "googlemail.co.uk",
    ("b", "t", 10, "uk"): "btinternet.com",
    ("s", "y", 3, "com"): "sky.com",
    ("s", "y", 3, "uk"): "sky.com",
    ("t", "k", 8, "net"): "talktalk.net",
    ("v", "a", 11, "com"): "virginmedia.com",
    ("p", "s", 4, "net"): "plus.net",
    ("g", "o", 6, "uk"): "gmx.co.uk",
    # European
    ("l", "e", 4, "fr"): "live.fr",
    ("f", "e", 4, "fr"): "free.fr",
    ("o", "e", 6, "fr"): "orange.fr",
    ("s", "r", 3, "fr"): "sfr.fr",
    ("g", "x", 3, "de"): "gmx.de",
    ("w", "b", 3, "de"): "web.de",
    ("t", "e", 8, "de"): "t-online.de",
}

KNOWN_CONSUMER_DOMAINS: Set[str] = {
    "gmail.com", "googlemail.com", "googlemail.co.uk", "outlook.com",
    "hotmail.com", "hotmail.co.uk", "live.com", "live.co.uk", "live.fr",
    "icloud.com", "yahoo.com", "yahoo.co.uk", "aol.com", "aol.co.uk",
    "btinternet.com", "protonmail.com", "sky.com", "virginmedia.com",
    "talktalk.net", "me.com", "msn.com", "gmx.com", "gmx.co.uk", "gmx.de",
    "web.de", "t-online.de", "free.fr", "orange.fr", "sfr.fr", "plus.net",
    "zoho.com", "yandex.com", "mac.com", "mail.com",
}

# Generic placeholder / spam phrases in Bark project_detail
GENERIC_SPAM_PHRASES: Set[str] = {
    "",
    "11111",
    "hgggh",
    "ham snadwhich",
    "why why why",
    "website help",
    "good website",
    "it will be fun",
    "not sure where to start",
    "i want to sell stuff!",
    "i need a price before we go any further",
    "need to move my current website",
    "i would like to improve my current website to be better",
    "i am looking for a talented software developer.",
    "build website",
    "need a website",
    "website",
    "just looking",
    "show them",
    "test",
    "testing",
    "asdf",
    "qwerty",
}

# Ambiguous UK town names that collide with common English words or surnames
AMBIGUOUS_UK_TOWNS: Set[str] = {
    "bath",
    "stone",
    "stanley",
    "reading",
    "wells",
    "deal",
    "march",
    "street",
    "sandwich",
    "battle",
    "ware",
    "hook",
    "flint",
    "hope",
    "hitchin",
    "settle",
    "wigton",
    "grange",
}

TENDER_KEYWORDS: Set[str] = {
    "tender",
    "contract opportunity",
    "public-sector tender",
    "procurement",
    "framework contract",
    "framework agreement",
    "academy trust",
    "district council",
    "city council",
    "borough council",
    "county council",
    "nhs trust",
    "british business bank",
}

# Curated set of the ~200 most common UK and US first names (lowercased)
COMMON_FIRST_NAMES: Set[str] = {
    "adam", "alan", "alex", "alexander", "alexandra", "ali", "alice", "alicia", "amanda", "amber",
    "amy", "andrew", "andy", "ann", "anna", "anne", "anthony", "ashley", "barbara", "barry",
    "ben", "benjamin", "beth", "bethany", "billy", "bob", "brad", "bradley", "brandon", "brian",
    "callum", "cameron", "carl", "carol", "caroline", "catherine", "charles", "charlie", "charlotte",
    "chelsea", "chloe", "chris", "christian", "christina", "christine", "christopher", "claire",
    "colin", "connor", "craig", "dale", "dan", "daniel", "danielle", "danny", "dave", "david",
    "dean", "deborah", "dennis", "derek", "diane", "dominic", "donna", "dylan", "edward", "elizabeth",
    "ella", "elliot", "elliott", "emily", "emma", "eric", "ethan", "eve", "fiona", "francesca",
    "frank", "gary", "geoff", "geoffrey", "george", "georgia", "gerald", "gillian", "gordon", "grace",
    "graham", "grant", "greg", "guy", "hannah", "harry", "harvey", "hayley", "heather", "helen",
    "henry", "ian", "jack", "jackson", "jacob", "jade", "jake", "james", "jamie", "jane",
    "janet", "jason", "jean", "jeff", "jennifer", "jenny", "jeremy", "jessica", "jill", "jim",
    "joan", "joanne", "joe", "john", "jonathan", "jordan", "joseph", "josh", "joshua", "judith",
    "julia", "julie", "justin", "karen", "karl", "kate", "katie", "kay", "keith", "kelly",
    "kelsey", "ken", "kenneth", "kevin", "kieran", "kim", "kirsty", "kyle", "laura", "lauren",
    "lawrence", "leanne", "lee", "lewis", "liam", "linda", "lisa", "louis", "louise", "lucas",
    "lucy", "luke", "lydia", "malcolm", "marc", "marcus", "margaret", "maria", "mark", "martin",
    "mary", "matthew", "max", "megan", "michael", "michelle", "mike", "mohammed", "molly", "morgan",
    "natalie", "nathan", "neil", "nicholas", "nick", "nicola", "nigel", "oliver", "olivia", "owen",
    "paige", "pat", "patrick", "paul", "paula", "pete", "peter", "phil", "philip", "philippa",
    "rachel", "ray", "raymond", "rebecca", "richard", "rob", "robert", "robin", "roger", "ronald",
    "rosie", "ross", "roy", "russell", "ryan", "sam", "samantha", "samuel", "sarah", "scott",
    "sean", "shane", "sharon", "shaun", "shirley", "simon", "sophie", "stacey", "stacy", "stephanie",
    "stephen", "steve", "steven", "stewart", "stuart", "sue", "susan", "terry", "thomas", "tim",
    "timothy", "toby", "tom", "tommy", "tony", "tracey", "tracy", "trevor", "valerie", "vanessa",
    "vicky", "victor", "victoria", "vincent", "warren", "wayne", "wendy", "william", "yasmin", "yvonne",
    "zoe", "fisal", "milan",
}


def is_rare_or_distinctive_name(name: Optional[str]) -> bool:
    """Return True if first name is uncommon / distinctive (not in COMMON_FIRST_NAMES)."""
    if not name:
        return False
    first = re.sub(r"[^a-zA-Z\-]", "", name.strip().split()[0]).lower()
    return len(first) >= 3 and first not in COMMON_FIRST_NAMES


def extract_names_from_text(
    detail: str,
    summary: str = "",
    custom_fields: Optional[Dict[str, str]] = None,
    buyer_name: Optional[str] = None,
) -> List[str]:
    """
    Extract full names, author names, or pen names from project detail or custom fields.
    e.g. 'Daisy Crone' (57798216), 'A K Spackman' (57716078), 'Maddie' (57732297).
    """
    cf_vals = list(custom_fields.values()) if custom_fields else []
    combined = f"{detail} {summary} {' '.join(cf_vals)}"
    extracted: List[str] = []

    # 1. Quoted capitalized names (e.g., “Daisy Crone”)
    quotes = re.findall(r"[\"\'\“\”]([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)[\"\'\“\”]", combined)
    for q in quotes:
        q_clean = q.strip()
        if not any(stop in q_clean.lower() for stop in ("view attached", "web design", "logo design", "united kingdom", "the colombian")):
            extracted.append(q_clean)

    # 2. Author patterns (e.g., authors name 'A K Spackman', by author '...')
    authors = re.findall(r"(?:author(?:'s)?\s+name|authors\s+name|by\s+author|author\s*:?)\s*[\'\"“]?([A-Za-z\s.-]+)[\'\"”]?", combined, re.IGNORECASE)
    for a in authors:
        a_clean = a.strip().strip("'\"“”")
        if len(a_clean.split()) >= 2 or re.search(r"[A-Z]\s+[A-Z]", a_clean):
            extracted.append(a_clean)

    # 3. Message sign-offs (e.g. 'Thanks so much!\nMaddie')
    signoffs = re.findall(r"(?:thanks|cheers|regards|best)[\s\w!,-]{0,30}\n+([A-Z][a-z]+)\s*$", detail.strip(), re.IGNORECASE)
    for s in signoffs:
        s_clean = s.strip()
        if s_clean.lower() not in ("thanks", "cheers", "regards", "best", "you"):
            extracted.append(s_clean)

    # 4. If buyer has a first name only and an author/full name contains a surname, produce combined name
    if buyer_name and len(buyer_name.split()) == 1:
        for fn in list(extracted):
            parts = fn.split()
            if len(parts) >= 2 and parts[-1].lower() not in ("co", "ltd", "uk", "business"):
                combined_name = f"{buyer_name} {parts[-1]}"
                if combined_name not in extracted:
                    extracted.append(combined_name)

    return list(dict.fromkeys(extracted))


def check_person_local_mask_plausibility(
    full_name: Optional[str],
    buyer_first_name: Optional[str],
    mask_info: EmailMaskInfo,
    extra_handles: Optional[List[str]] = None,
) -> bool:
    """
    Check if a candidate person's name matches Bark's local-part mask attributes.
    e.g. 'Daisy Crone' -> 'daisycrone' (10 chars, starts 'd', ends 'e') matches d********e
    e.g. 'Vyyshnav' -> 'vyyshnav' (8 chars, starts 'v', ends 'v') matches v******v
    e.g. 'Adrian Spackman' -> 'adrian.spackman' (15 chars, starts 'a', ends 'n') matches a*************n
    e.g. 'A K Spackman' -> 'adriankspackman' (15 chars, starts 'a', ends 'n') matches a*************n
    """
    if not mask_info.local_exact_length or not mask_info.local_first_char or not mask_info.local_last_char:
        return False

    target_len = mask_info.local_exact_length
    first_char = mask_info.local_first_char.lower()
    last_char = mask_info.local_last_char.lower()

    candidates: Set[str] = set()
    names_to_try = []
    if full_name:
        names_to_try.append(full_name.strip())
    if buyer_first_name and buyer_first_name != full_name:
        names_to_try.append(buyer_first_name.strip())
    if extra_handles:
        for h in extra_handles:
            if h:
                names_to_try.append(h.strip())

    for n in names_to_try:
        clean_n = re.sub(r"[^a-zA-Z\s.-]", "", n).lower()
        parts = [p for p in re.split(r"[\s.-]+", clean_n) if p]
        if not parts:
            continue

        if len(parts) == 1:
            candidates.add(parts[0])
        elif len(parts) == 2:
            f, l = parts[0], parts[1]
            candidates.add(f"{f}{l}")
            candidates.add(f"{f}.{l}")
            candidates.add(f"{f}_{l}")
            candidates.add(f"{f}-{l}")
            candidates.add(f"{l}{f}")
            candidates.add(f"{l}.{f}")
            candidates.add(f"{f[0]}{l}")
            candidates.add(f"{f[0]}.{l}")
            candidates.add(f"{f}{l[0]}")
            candidates.add(f"{f}.{l[0]}")
            candidates.add(f)
            candidates.add(l)
        elif len(parts) >= 3:
            f, m, l = parts[0], parts[1], parts[-1]
            candidates.add(f"{f}{l}")
            candidates.add(f"{f}.{l}")
            candidates.add(f"{f}{m}{l}")
            candidates.add(f"{f}.{m}.{l}")
            candidates.add(f"{f[0]}{m[0]}{l}")
            candidates.add(f"{f}{m[0]}{l}")
            candidates.add(f"{f[0]}.{m[0]}.{l}")
            candidates.add(f"{f[0]}{l}")
            candidates.add(f"{f[0]}.{l}")
            candidates.add(f)
            candidates.add(l)

    if last_char.isdigit():
        base_candidates = list(candidates)
        for base in base_candidates:
            candidates.add(f"{base}{last_char}")
            candidates.add(f"{base}.{last_char}")
            for d in range(10):
                candidates.add(f"{base}{d}{last_char}")

    for cand in candidates:
        if (
            len(cand) == target_len
            and cand[0] == first_char
            and cand[-1] == last_char
        ):
            return True

    return False


def classify_discovery_track(
    detail: str,
    custom_fields: Dict[str, str],
    email_info: EmailMaskInfo,
    buyer_name: Optional[str] = None,
    is_new_website_build: bool = False,
    is_tender: bool = False,
    biz_scale: Optional[str] = None,
) -> str:
    """
    Classify lead into:
    - 'established_business' (Track A): updating existing site, custom corporate domain, or established org/charity/school/club.
    - 'pre_launch_founder' (Track B): creating new website, no logo, sole trader, or startup/launching phrases with consumer email.
    """
    full_text = f"{detail} {' '.join(custom_fields.values())}".lower()

    # Track A conditions:
    if not email_info.is_consumer_provider and email_info.domain_name_length:
        return "established_business"

    req = custom_fields.get("Which is your web design requirement?", "").lower()
    if any(k in req for k in ("update", "redesign", "improve", "modify", "move")):
        return "established_business"
    if any(k in full_text for k in ("current website", "existing website", "redesign my website", "update our website")):
        return "established_business"

    scale = (biz_scale or custom_fields.get("What type of business is this for?") or "").lower()
    if any(k in scale for k in ("medium", "large", "10 - 29", "30 - 99", "over 50", "charity", "school", "trust", "academy")):
        return "established_business"

    if is_tender:
        return "established_business"

    # Track B conditions:
    has_no_logo = "no - i do not have a logo" in full_text or "no logo" in full_text
    is_sole_trader = any(k in scale for k in ("sole trader", "self-employed", "new business", "start-up", "startup"))

    startup_keywords = (
        "setting up",
        "starting a business",
        "starting a new business",
        "emerging brand",
        "business plan",
        "startup",
        "start-up",
        "launching",
        "launch a",
        "pre-launch",
        "new venture",
        "debut album",
        "debut book",
        "author",
        "book cover",
        "my brand",
        "selling my",
        "opening a",
        "jewellery business",
    )
    has_startup_wording = any(kw in full_text for kw in startup_keywords)

    if (is_new_website_build or has_no_logo or is_sole_trader or has_startup_wording) and email_info.is_consumer_provider:
        return "pre_launch_founder"

    if is_new_website_build:
        return "pre_launch_founder"

    return "established_business"


def clean_text(value: Optional[str]) -> str:
    """Iteratively unescape HTML entities (e.g. &amp;amp;, &#039;) until stable and normalize whitespace."""
    if not value:
        return ""
    val = str(value)
    while True:
        new_val = html.unescape(val)
        if new_val == val:
            break
        val = new_val
    return re.sub(r"\s+", " ", val).strip()


def parse_masked_email(raw_email: Optional[str]) -> EmailMaskInfo:
    """
    Parse Bark masked email into deterministic structural constraints.
    Accurately decodes UK/international consumer providers and multi-part TLD corporate domains.
    """
    if not raw_email or "@" not in raw_email:
        return EmailMaskInfo(raw_email=raw_email, is_consumer_provider=True)

    raw_clean = raw_email.strip().lower()
    local_part, domain_part = raw_clean.rsplit("@", 1)
    if "." not in domain_part:
        return EmailMaskInfo(raw_email=raw_email, is_consumer_provider=True)

    # Local-part mask parsing (e.g. j*****************s)
    local_first = local_part[0] if local_part else None
    local_last = local_part[-1] if local_part else None
    local_len = len(local_part)
    local_has_mask = any(c in local_part for c in ("*", "•"))

    masked_prefix, last_tld = domain_part.rsplit(".", 1)
    if not masked_prefix:
        return EmailMaskInfo(
            raw_email=raw_email,
            is_consumer_provider=True,
            local_first_char=local_first,
            local_last_char=local_last,
            local_exact_length=local_len,
            local_has_mask=local_has_mask,
        )

    first_char = masked_prefix[0]
    last_char = masked_prefix[-1]
    name_len = len(masked_prefix)

    # Check known consumer domain mappings
    key = (first_char, last_char, name_len, last_tld)
    if key in CONSUMER_DOMAINS_MAP:
        provider = CONSUMER_DOMAINS_MAP[key]
        return EmailMaskInfo(
            raw_email=raw_email,
            is_consumer_provider=True,
            consumer_provider=provider,
            domain_first_char=first_char,
            domain_last_char=last_char,
            domain_name_length=name_len,
            detected_root_domain_length=None,
            root_starts_with=None,
            root_ends_with=None,
            detected_tld=provider.split(".", 1)[1] if "." in provider else last_tld,
            tld=last_tld,
            local_first_char=local_first,
            local_last_char=local_last,
            local_exact_length=local_len,
            local_has_mask=local_has_mask,
        )

    # Check unmasked consumer domain (e.g. if email was revealed or domain wasn't masked)
    if domain_part in KNOWN_CONSUMER_DOMAINS:
        return EmailMaskInfo(
            raw_email=raw_email,
            is_consumer_provider=True,
            consumer_provider=domain_part,
            domain_first_char=first_char,
            domain_last_char=last_char,
            domain_name_length=name_len,
            detected_root_domain_length=None,
            root_starts_with=None,
            root_ends_with=None,
            detected_tld=domain_part.split(".", 1)[1] if "." in domain_part else last_tld,
            tld=last_tld,
            local_first_char=local_first,
            local_last_char=local_last,
            local_exact_length=local_len,
            local_has_mask=local_has_mask,
        )

    # Corporate / Custom Domain: decode root domain length and multi-part TLD
    detected_tld = last_tld
    detected_root_len = name_len
    root_starts = first_char
    root_ends: Optional[str] = last_char
    is_academic = (last_tld in ("edu", "ac"))
    is_government = (last_tld in ("gov",))

    if last_tld == "uk":
        # In Bark, <root>.co.uk is masked as <first_char>****o.uk (length is len(root) + 3 for '.co')
        # The 'o' is from '.co', NOT the last letter of the root domain.
        if last_char == "o" and name_len > 3:
            detected_tld = "co.uk"
            detected_root_len = name_len - 3
            root_ends = None
        elif last_char == "g" and name_len > 4:
            # <root>.org.uk
            detected_tld = "org.uk"
            detected_root_len = name_len - 4
            root_ends = None
        elif last_char == "c" and name_len > 3:
            # <root>.ac.uk (academic)
            detected_tld = "ac.uk"
            detected_root_len = name_len - 3
            root_ends = None
            is_academic = True
        elif last_char == "v" and name_len > 4:
            # <root>.gov.uk (government)
            detected_tld = "gov.uk"
            detected_root_len = name_len - 4
            root_ends = None
            is_government = True
        elif last_char == "t" and name_len > 4:
            # <root>.net.uk
            detected_tld = "net.uk"
            detected_root_len = name_len - 4
            root_ends = None

    return EmailMaskInfo(
        raw_email=raw_email,
        is_consumer_provider=False,
        consumer_provider=None,
        domain_first_char=first_char,
        domain_last_char=last_char,
        domain_name_length=name_len,
        detected_root_domain_length=detected_root_len,
        root_starts_with=root_starts,
        root_ends_with=root_ends,
        detected_tld=detected_tld,
        tld=last_tld,
        is_academic=is_academic,
        is_government=is_government,
        local_first_char=local_first,
        local_last_char=local_last,
        local_exact_length=local_len,
        local_has_mask=local_has_mask,
    )


def extract_phone_info(raw_phone: Optional[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Normalize UK and international phone numbers.
    Returns: (phone_prefix, phone_type, normalized_phone)
    Never reports '004' as an area code.
    """
    if not raw_phone:
        return None, None, None

    cleaned = str(raw_phone).strip()
    # Normalize +44 and 0044
    cleaned = re.sub(r"^\+44\s*", "0", cleaned)
    cleaned = re.sub(r"^0044\s*", "0", cleaned)
    # Add leading 0 on UK numbers starting with 7 (e.g. 752... -> 0752...)
    if re.match(r"^7\d", cleaned):
        cleaned = "0" + cleaned

    # 1. UK Mobile (07xxx)
    if cleaned.startswith("07"):
        prefix_match = re.match(r"^(07\d{1,2})", cleaned)
        prefix = prefix_match.group(1) if prefix_match else "07"
        return prefix, "uk_mobile", cleaned

    # 2. UK Landline (01xxx or 02xxx)
    if cleaned.startswith("01") or cleaned.startswith("02"):
        prefix_match = re.match(r"^(0[12]\d{1,4})", cleaned)
        prefix = prefix_match.group(1) if prefix_match else cleaned[:4]
        return prefix, "uk_landline", cleaned

    # 3. UK Non-geographic / Freephone (03xxx or 08xxx)
    if cleaned.startswith("03") or cleaned.startswith("08"):
        prefix_match = re.match(r"^(0[38]\d{1,2})", cleaned)
        prefix = prefix_match.group(1) if prefix_match else cleaned[:4]
        return prefix, "uk_landline", cleaned

    # 4. US / NANP 3-digit area code
    us_match = re.match(r"^\(?([2-9]\d{2})\)?", cleaned)
    if us_match:
        return us_match.group(1), "us_phone", cleaned

    return None, "unknown", cleaned


def is_gibberish_or_empty(text: str) -> bool:
    """Detect empty strings, keyboard mashes ('11111', 'hgggh', 'buoigoi'), or spam."""
    normalized = text.lower().strip()
    if normalized in GENERIC_SPAM_PHRASES:
        return True
    if len(normalized) < 4:
        return True
    # Repeating single character or digits
    if re.match(r"^(.)\1+$", normalized):
        return True
    # No spaces, short, and no vowels or all vowels (e.g. 'hgggh', 'nhvgcy')
    if " " not in normalized and len(normalized) < 8 and re.match(r"^[a-z0-9]+$", normalized):
        vowels = sum(1 for c in normalized if c in "aeiou")
        if vowels == 0 or vowels == len(normalized):
            return True
    return False


def extract_unmasked_urls_and_contacts(
    detail: str,
    summary: str,
    custom_fields: Dict[str, str],
) -> Tuple[List[str], List[str]]:
    """Scan all text fields for unmasked URLs, domains, and obfuscated emails/phones."""
    all_texts = [detail, summary] + list(custom_fields.values())
    combined = " ".join(t for t in all_texts if t)

    # 1. Unmasked URLs
    url_pattern = re.compile(
        r"https?://(?:www\.)?[-a-zA-Z0-9@:%._+~#=]{1,256}\.[a-zA-Z0-9()]{1,6}\b[-a-zA-Z0-9()@:%_+.~#?&/=]*"
    )
    domain_pattern = re.compile(
        r"\b(?:[a-zA-Z0-9-]+\.)+(?:com|co\.uk|org\.uk|ac\.uk|gov\.uk|net|org|io|dev|app|store|tech|co|online|shop)\b"
    )

    found_urls = set()
    for u in url_pattern.findall(combined):
        found_urls.add(u.strip())
    for d in domain_pattern.findall(combined):
        d_clean = d.strip().lower()
        if not any(cons in d_clean for cons in ("gmail.com", "bark.com", "stripe.com")):
            if not any(d_clean in u for u in found_urls):
                found_urls.add(f"https://{d_clean}")

    # 2. Obfuscated emails (e.g. merlin/joyce/018/@gmail./com or name [at] gmail . com)
    found_contacts = set()
    # Slash-separated email pattern
    p1 = re.findall(
        r"([a-zA-Z0-9._%+-]+(?:/[a-zA-Z0-9._%+-]+)+/@(?:[a-zA-Z0-9.-]+/)+[a-zA-Z]{2,})",
        combined,
    )
    for m in p1:
        clean_m = m.replace("/", "")
        found_contacts.add(clean_m)

    # Spaced email pattern
    p2 = re.findall(
        r"([a-zA-Z0-9._%+-]+(?:\s*@\s*|\s*\[at\]\s*)[a-zA-Z0-9.-]+\s*\.\s*[a-zA-Z]{2,})",
        combined,
    )
    for m in p2:
        clean_m = re.sub(r"\s+", "", m).replace("[at]", "@")
        found_contacts.add(clean_m)

    # Obfuscated phone pattern (e.g. '078•• ••••••' or '0 7 7 1 2 ...')
    p3 = re.findall(r"\b0\s*7(?:\s*\d){8,9}\b", combined)
    for m in p3:
        clean_phone = re.sub(r"\s+", "", m)
        found_contacts.add(clean_phone)

    return sorted(found_urls), sorted(found_contacts)


def detect_tender_opportunity(text: str) -> Tuple[bool, Optional[str]]:
    """Detect if lead is a public-sector tender contract (councils, NHS, £20k+ contract, etc.)."""
    lower = text.lower()
    for kw in TENDER_KEYWORDS:
        if kw in lower:
            # Try to identify public agency name
            for agency in (
                "British Business Bank Plc",
                "British Business Bank",
                "Truro & Penwith Academy Trust",
                "Derry City and Strabane District Council",
                "City of Edinburgh Council",
                "NHS Trust",
            ):
                if agency.lower() in lower:
                    return True, agency
            return True, None
    return False, None


def extract_custom_field_insights(custom_fields: Dict[str, str]) -> Dict[str, Any]:
    """Pull key commercial signals (size, full description, budget, industry, new site intent) from custom form answers."""
    biz_scale = (
        custom_fields.get("What type of business is this for?") or
        custom_fields.get("How big is your organisation?") or
        custom_fields.get("What type of organisation is this for?") or
        custom_fields.get("Which type of business is this for?") or ""
    )

    desc_fragments: List[str] = []
    desc_target_keys = [
        "Please give a detailed description of your software requirement",
        "What type of website do you want developed?",
        "What features do you require?",
        "What updates to the website would you like?",
        "What do you need developing?",
        "Which are your website needs?",
        "Which is your web design requirement?",
        "Please describe your project",
    ]
    for key, val in custom_fields.items():
        if any(target.lower() in key.lower() for target in desc_target_keys):
            if val and val not in desc_fragments:
                desc_fragments.append(val)

    budget = (
        custom_fields.get("What is your estimated budget for this project?") or
        custom_fields.get("What is your budget for the project?") or
        custom_fields.get("Do you have a budget in mind?") or ""
    )

    industry = (
        custom_fields.get("What industry do you operate in?") or
        custom_fields.get("Which industries are you considering?") or ""
    )

    hiring_intent = (
        custom_fields.get("How likely are you to make a hiring decision?") or ""
    )

    req_type = custom_fields.get("Which is your web design requirement?", "").lower()
    is_new_build = "create a new website" in req_type or "new website" in req_type

    return {
        "business_scale": biz_scale,
        "additional_description": " | ".join(desc_fragments),
        "budget": budget,
        "industry": industry,
        "hiring_intent": hiring_intent,
        "is_new_website_build": is_new_build,
    }


def compute_enrichability_score(
    email_info: EmailMaskInfo,
    buyer_name: Optional[str],
    detail: str,
    custom_insights: Dict[str, Any],
    unmasked_urls: List[str],
    city: Optional[str],
    attached_images: Optional[List[str]] = None,
    extracted_names: Optional[List[str]] = None,
) -> int:
    """Compute deterministic pre-enrichment score (0 to 100)."""
    score = 50

    # 1. Custom business domain (+25)
    if not email_info.is_consumer_provider and email_info.domain_name_length:
        score += 25
    else:
        # Only penalize consumer domain if NO images, NO rare name, NO startup/commercial clue, and NO high budget
        has_signal = bool(
            attached_images
            or unmasked_urls
            or (extracted_names and len(extracted_names) > 0)
            or is_rare_or_distinctive_name(buyer_name)
            or any(b in (custom_insights.get("budget") or "") for b in ("£1,000", "£2,000", "£5,000"))
        )
        if not has_signal:
            score -= 10

    # 2. Unmasked URL discovered (+25)
    if unmasked_urls:
        score += 25

    # 3. Attached images (+15)
    if attached_images:
        score += 15

    # 4. Name Distinctiveness Boost (+15 to +20)
    has_full_name = (buyer_name and len(buyer_name.strip().split()) >= 2) or bool(extracted_names)
    if has_full_name:
        score += 20
    elif is_rare_or_distinctive_name(buyer_name):
        score += 15
    elif not buyer_name:
        score -= 10

    # 5. Budget Boost (£1,000+) (+15)
    budget = custom_insights.get("budget", "")
    if any(b in budget for b in ("£1,000", "£2,000", "£5,000", "over")):
        score += 15

    # 6. Specific industry / business scale (+15)
    biz_scale = custom_insights.get("business_scale", "")
    if any(tag in biz_scale for tag in ("Medium", "Large", "10 - 29", "30 - 99", "over 50", "Charity", "Bowls club", "Club", "Trust")):
        score += 15

    # 7. Informative text length across all fields
    full_text = f"{detail} {custom_insights.get('additional_description', '')}".strip()
    if len(full_text) >= 60:
        score += 10
    elif len(full_text) < 15 and not attached_images and "bowls" not in biz_scale.lower():
        score -= 20

    # 8. Ambiguous city / large city penalty
    if city and city.lower() in AMBIGUOUS_UK_TOWNS:
        score -= 5

    return max(0, min(100, score))


def classify_signal_tier(
    email_info: EmailMaskInfo,
    primary_detail: str,
    custom_insights: Dict[str, Any],
    project_title: Optional[str] = None,
    unmasked_urls: Optional[List[str]] = None,
    enrichability_score: int = 50,
    is_tender: bool = False,
    buyer_name: Optional[str] = None,
    attached_images: Optional[List[str]] = None,
    extracted_names: Optional[List[str]] = None,
) -> Tuple[str, Optional[str]]:
    """Assign 'high', 'medium', or 'low_signal_skip' based on commercial agency value."""
    title = (project_title or "").strip()
    full_text = f"{primary_detail} {custom_insights.get('additional_description', '')}".strip()
    hiring_intent = custom_insights.get("hiring_intent", "").lower()
    biz_scale = custom_insights.get("business_scale", "")
    industry = custom_insights.get("industry", "")
    budget = custom_insights.get("budget", "")

    # 1. Hard Skip: B2C non-commercial categories
    if title == "CV Writing":
        return "low_signal_skip", "Irrelevant B2C category: CV Writing"

    # 2. Hard Skip: Explicit non-hiring or personal requirement
    if "not hiring anyone" in hiring_intent or "not looking to hire" in hiring_intent:
        return "low_signal_skip", "Buyer explicitly stated 'Not hiring anyone'"

    if any(p in full_text.lower() for p in ("personal project", "personal requirement", "school homework")):
        return "low_signal_skip", "Personal requirement or non-commercial inquiry"

    # 3. Hard Skip: Spam or gibberish (e.g. 'ham snadwhich', '11111', 'hgggh')
    p_lower = primary_detail.strip().lower()
    if p_lower in ("ham snadwhich", "hgggh", "11111", "asdf", "qwerty", "test", "testing"):
        if not unmasked_urls and not attached_images:
            return "low_signal_skip", f"Spam or gibberish description: '{primary_detail}'"

    # If primary_detail is empty, check if custom_fields or images or rare name carry signal
    if not primary_detail.strip():
        has_custom_signal = bool(
            custom_insights.get("additional_description")
            or attached_images
            or unmasked_urls
            or is_rare_or_distinctive_name(buyer_name)
            or any(tag in biz_scale for tag in ("Bowls club", "Club", "Large", "Medium", "Charity", "Small business", "Sole trader", "Business"))
            or (custom_insights.get("industry") and custom_insights.get("industry") not in ("Business services", "Other", ""))
        )
        if not has_custom_signal:
            return "low_signal_skip", "Empty project description without identifying form responses"

    # 4. Tender Opportunities: Keep actionable so Judge can systematically flag them
    if is_tender:
        return "high", None

    # 5. Non-consumer corporate domain is always high signal
    if not email_info.is_consumer_provider and email_info.domain_name_length:
        return "high", None

    # 6. Unmasked URL discovered
    if unmasked_urls:
        return "high", None

    # 7. Attached images: always keep actionable for multimodal clue extraction
    if attached_images:
        return "high" if len(full_text) > 20 else "medium", None

    # 8. Established business size / Organization (including Bowls club 57780403)
    if any(tag in biz_scale for tag in ("Medium business", "Large business", "10 - 29", "30 - 99", "over 50", "Charity", "Bowls club", "Club", "Trust")):
        return "high", None

    # 9. High budget (£1,000+)
    if any(b in budget for b in ("£1,000", "£2,000", "£5,000", "over")):
        return "high", None

    # 10. Full Name (first + last in buyer_name or extracted from text, e.g. Daisy Crone 57798216, Adrian Spackman 57716078)
    has_full_name = (buyer_name and len(buyer_name.strip().split()) >= 2) or bool(extracted_names)
    if has_full_name:
        return "high", None

    # 11. Rare or distinctive first name (e.g. Vyyshnav, Betül, Aislinn, Yewande, Serhii-Andrii, Preslee)
    if is_rare_or_distinctive_name(buyer_name):
        return "high" if len(full_text) >= 20 else "medium", None

    # 12. Specific startup/niche pivot words (dental, ear care, jewellery, wool, album, etc.)
    startup_keywords = (
        "setting up", "starting a business", "business plan", "startup", "emerging brand",
        "dental", "microsuction", "ear care", "reiki", "jewellery", "bespoke", "wool",
        "car listing", "album", "debut album", "author", "book cover", "sanctuary"
    )
    if any(kw in full_text.lower() for kw in startup_keywords):
        return "high" if len(full_text) >= 40 else "medium", None

    # 13. Low enrichability filter: Common first name ONLY + consumer email + generic industry + minimal description
    is_first_name_only = not buyer_name or len(buyer_name.strip().split()) <= 1
    is_generic_industry = industry in ("Business services", "Creative industries", "Other", "")
    if is_first_name_only and email_info.is_consumer_provider and len(full_text) < 40 and is_generic_industry:
        return "low_signal_skip", "Low signal: first name only, consumer email, generic industry, minimal description"

    # 14. Graphic / Logo design without commercial or founder signal
    if title in ("Graphic Design", "Logo Design"):
        if not attached_images and not has_full_name and not is_rare_or_distinctive_name(buyer_name):
            if not any(tag in biz_scale for tag in ("Small business", "Medium", "Charity")):
                return "low_signal_skip", f"Personal or low-budget design inquiry: {title}"

    if len(full_text) >= 25 or enrichability_score >= 40:
        return "medium", None

    return "low_signal_skip", "Insufficient commercial identifying clues"


def normalize_single_lead(raw: Dict[str, Any]) -> CleanedLeadInput:
    """Convert one raw Bark lead dictionary into a clean CleanedLeadInput model."""
    project_id = int(raw["project_id"])
    email_info = parse_masked_email(raw.get("buyer_email"))
    detail = clean_text(raw.get("project_detail"))
    title = clean_text(raw.get("project_title")) or None
    summary = clean_text(raw.get("summary"))
    buyer_share_name = clean_text(raw.get("buyer_share_name")) or None
    city_string = clean_text(raw.get("city_string")) or None
    postcode = clean_text(raw.get("project_postcode")) or None
    country = clean_text(raw.get("bark_country_name")) or None

    cleaned_fields: Dict[str, str] = {}
    for item in raw.get("custom_fields") or []:
        q = clean_text(item.get("question"))
        a = clean_text(item.get("answer"))
        if q and a:
            cleaned_fields[q] = a

    # Mine unmasked URLs and obfuscated contacts
    unmasked_urls, obfuscated_contacts = extract_unmasked_urls_and_contacts(
        detail=detail,
        summary=summary,
        custom_fields=cleaned_fields,
    )

    # Phone normalization
    prefix, phone_type, norm_phone = extract_phone_info(raw.get("buyer_telephone"))

    # Tender detection
    combined_text = f"{detail} {summary} {' '.join(cleaned_fields.values())}"
    is_tender, _ = detect_tender_opportunity(combined_text)

    # Custom insights
    insights = extract_custom_field_insights(cleaned_fields)

    # Images
    attached_images: List[str] = []
    for img in raw.get("images") or []:
        if isinstance(img, str) and img.startswith("http"):
            attached_images.append(img)
        elif isinstance(img, dict) and img.get("image"):
            attached_images.append(img["image"])
        elif isinstance(img, dict) and img.get("url"):
            attached_images.append(img["url"])

    # Extract full names / author names / aliases from text
    extracted_names = extract_names_from_text(
        detail=detail,
        summary=summary,
        custom_fields=cleaned_fields,
        buyer_name=buyer_share_name,
    )

    # Viability score
    enrich_score = compute_enrichability_score(
        email_info=email_info,
        buyer_name=buyer_share_name,
        detail=detail,
        custom_insights=insights,
        unmasked_urls=unmasked_urls,
        city=city_string,
        attached_images=attached_images,
        extracted_names=extracted_names,
    )

    tier, skip_reason = classify_signal_tier(
        email_info=email_info,
        primary_detail=detail,
        custom_insights=insights,
        project_title=title,
        unmasked_urls=unmasked_urls,
        enrichability_score=enrich_score,
        is_tender=is_tender,
        buyer_name=buyer_share_name,
        attached_images=attached_images,
        extracted_names=extracted_names,
    )

    # Classify discovery track
    if tier == "low_signal_skip":
        discovery_track = "skipped"
    else:
        discovery_track = classify_discovery_track(
            detail=detail,
            custom_fields=cleaned_fields,
            email_info=email_info,
            buyer_name=buyer_share_name,
            is_new_website_build=insights["is_new_website_build"],
            is_tender=is_tender,
            biz_scale=insights.get("business_scale"),
        )

    # Synthesize comprehensive description
    if detail and insights["additional_description"]:
        full_desc = f"{detail} | Specific Requirements: {insights['additional_description']}"
    elif insights["additional_description"]:
        full_desc = insights["additional_description"]
    else:
        full_desc = detail

    return CleanedLeadInput(
        project_id=project_id,
        buyer_user_id=raw.get("buyer_user_id"),
        buyer_share_name=buyer_share_name,
        email_info=email_info,
        phone_prefix=prefix,
        phone_type=phone_type,
        phone_area_code=prefix,
        raw_phone=norm_phone,
        city_string=city_string,
        postcode=postcode,
        country=country,
        project_title=title,
        project_detail=detail,
        full_description=full_desc,
        business_scale=insights["business_scale"] or None,
        budget=insights["budget"] or None,
        is_new_website_build=insights["is_new_website_build"],
        custom_fields=cleaned_fields,
        unmasked_urls=unmasked_urls,
        obfuscated_contacts=obfuscated_contacts,
        attached_images=attached_images,
        enrichability_score=enrich_score,
        is_tender_opportunity=is_tender,
        discovery_track=discovery_track,
        signal_tier=tier,
        skip_reason=skip_reason,
        posted_since=clean_text(raw.get("since")) or None,
    )


def load_and_filter_new_leads(
    input_path: Path = settings.RAW_INPUT_PATH,
    already_processed_ids: Optional[Set[int]] = None,
    category_filter: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Read full scraped JSON dump, deduplicate within the file, filter out
    previously processed project_ids, and split remaining leads by signal tier.
    """
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    raw_records: List[Dict[str, Any]] = json.loads(input_path.read_text(encoding="utf-8"))
    processed_set = already_processed_ids or set()

    seen_in_file: Set[int] = set()
    in_file_duplicates = 0
    already_processed_skipped = 0

    actionable_leads: List[CleanedLeadInput] = []
    low_signal_leads: List[CleanedLeadInput] = []

    for record in raw_records:
        pid = record.get("project_id")
        if pid is None:
            continue
        pid = int(pid)

        # 1. Deduplicate within current JSON file
        if pid in seen_in_file:
            in_file_duplicates += 1
            continue
        seen_in_file.add(pid)

        # 2. Delta filter against SQLite state registry
        if pid in processed_set:
            already_processed_skipped += 1
            continue

        # 3. Clean & classify
        cleaned = normalize_single_lead(record)

        # 4. Optional category filter
        if category_filter and cleaned.project_title not in category_filter:
            continue

        if cleaned.signal_tier == "low_signal_skip":
            low_signal_leads.append(cleaned)
        else:
            actionable_leads.append(cleaned)

    return {
        "total_raw_rows": len(raw_records),
        "unique_in_file": len(seen_in_file),
        "in_file_duplicates": in_file_duplicates,
        "already_processed_skipped": already_processed_skipped,
        "actionable_leads": actionable_leads,
        "low_signal_leads": low_signal_leads,
    }
