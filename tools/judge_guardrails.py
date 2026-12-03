import re
from typing import Any, Dict, List, Optional

from schemas.lead_schema import CleanedLeadInput, JudgedLeadOutput, SourceReference
from tools.parser_tool import check_person_local_mask_plausibility
from tools.search_tool import (
    assign_source_type,
    clean_phone_number,
    verify_domain_against_mask,
    verify_email_against_mask,
    verify_phone_against_prefix,
)

ROLE_INBOX_PREFIXES = (
    "info@",
    "hello@",
    "sales@",
    "admin@",
    "contact@",
    "enquiries@",
    "support@",
    "office@",
    "team@",
    "marketing@",
    "billing@",
    "press@",
    "help@",
)


def apply_deterministic_guardrails(
    result_dict: Dict[str, Any],
    lead: CleanedLeadInput,
) -> JudgedLeadOutput:
    """
    Enforce hard deterministic guardrails that override any LLM hallucinations:
    1. Nullifies masked emails containing '*' or '•'.
    2. Computes domain_mask_matched and email_matches_buyer_mask in Python.
    3. Validates discovered phone against visible phone_prefix.
    4. Detects public-sector tender brokers and flags them as suspected_tender_broker.
    5. Imposes strict confidence caps when entities lack domain matches or sources.
    6. Decouples qualification_status from confidence score.
    7. Standardizes source_type and filters invalid URLs.
    """
    # 1. Ensure baseline lead identity fields are intact
    result_dict["project_id"] = lead.project_id
    result_dict["buyer_name"] = lead.buyer_share_name
    result_dict["masked_email"] = lead.email_info.raw_email
    result_dict["phone_area_code"] = lead.phone_prefix or lead.phone_area_code
    result_dict["phone_prefix"] = lead.phone_prefix
    result_dict["lead_category"] = lead.project_title
    result_dict["city"] = lead.city_string
    result_dict["budget"] = lead.budget
    result_dict["project_detail"] = lead.project_detail
    result_dict["full_description"] = lead.full_description or lead.project_detail
    if not result_dict.get("reasoning"):
        result_dict["reasoning"] = "Evaluated and standardized by lead verification guardrails."

    # 2. Reject and nullify masked emails in all contact fields
    for k in ("discovered_email", "person_direct_email", "company_general_email"):
        val = result_dict.get(k)
        if val and (any(c in str(val) for c in ("*", "•")) or str(val) == lead.email_info.raw_email):
            result_dict[k] = None

    # 3. Clean role inboxes out of person_direct_email
    p_email = result_dict.get("person_direct_email")
    if p_email:
        p_email_clean = str(p_email).strip().lower()
        if any(p_email_clean.startswith(prefix) for prefix in ROLE_INBOX_PREFIXES):
            # Move to company_general_email if empty
            if not result_dict.get("company_general_email"):
                result_dict["company_general_email"] = p_email_clean
            result_dict["person_direct_email"] = None
            if result_dict.get("discovered_email") == p_email:
                result_dict["email_belongs_to"] = "organization_general"

    # 4. Clean source URLs & assign deterministic source_type
    raw_sources = result_dict.get("sources") or []
    cleaned_sources: List[Dict[str, str]] = []
    seen_urls = set()
    for s in raw_sources:
        url = ""
        facts = ""
        if isinstance(s, dict):
            url = str(s.get("url") or "").strip()
            facts = str(s.get("verified_facts") or "").strip()
        elif isinstance(s, SourceReference):
            url = s.url.strip()
            facts = s.verified_facts.strip()

        if url and url not in seen_urls and not url.endswith("://") and url != "None":
            # Exclude meta aggregator / Tavily search URLs
            if "tavily.com/knowledge" in url.lower():
                continue
            seen_urls.add(url)
            cleaned_sources.append({
                "url": url,
                "source_type": assign_source_type(url),
                "verified_facts": facts or "Source verified during discovery",
            })
    result_dict["sources"] = cleaned_sources

    # 5. Deterministic Local-Part Mask Corroboration
    local_mask_name_plausible = check_person_local_mask_plausibility(
        full_name=result_dict.get("person_full_name") or lead.buyer_share_name,
        buyer_first_name=lead.buyer_share_name,
        mask_info=lead.email_info,
    )
    result_dict["local_mask_name_plausible"] = local_mask_name_plausible
    result_dict["discovery_track"] = lead.discovery_track

    # 6. Deterministic Domain Mask Verification
    official_site = result_dict.get("official_website")
    if not lead.email_info.is_consumer_provider and lead.email_info.raw_email and official_site:
        is_dom_match = verify_domain_against_mask(official_site, lead.email_info.raw_email)
        result_dict["domain_mask_matched"] = is_dom_match
    else:
        result_dict["domain_mask_matched"] = False

    # 7. Deterministic Email Mask Verification
    cand_email = result_dict.get("person_direct_email") or result_dict.get("discovered_email")
    if cand_email and lead.email_info.raw_email:
        is_email_match = verify_email_against_mask(cand_email, lead.email_info.raw_email)
        result_dict["email_matches_buyer_mask"] = is_email_match
        if is_email_match:
            result_dict["person_direct_email"] = cand_email
            result_dict["discovered_email"] = cand_email
            result_dict["email_belongs_to"] = "buyer_individual"
            result_dict["is_verified_match"] = True
            result_dict["confidence_score"] = max(result_dict.get("confidence_score", 0), 95)
    else:
        result_dict["email_matches_buyer_mask"] = False

    # 8. Deterministic Phone Prefix Validation
    cand_phone = result_dict.get("person_direct_phone") or result_dict.get("discovered_phone")
    phone_prefix_matched = False
    if cand_phone and lead.phone_prefix:
        phone_matches = verify_phone_against_prefix(cand_phone, lead.phone_prefix)
        phone_prefix_matched = phone_matches
        if not phone_matches:
            # Prefix mismatch (e.g. 075 discovered when buyer phone is 077)
            if result_dict.get("phone_belongs_to") == "buyer_individual":
                result_dict["phone_belongs_to"] = "none"
            # Downgrade confidence score
            result_dict["confidence_score"] = min(result_dict.get("confidence_score", 0), 65)
            if result_dict.get("confidence_score", 0) < 70:
                result_dict["is_verified_match"] = False

    # 9. Tender-Broker / Reseller Detection
    is_tender = lead.is_tender_opportunity
    combined_desc = f"{lead.project_detail} {lead.full_description}".lower()
    if any(k in combined_desc for k in ("tender contract", "public-sector tender", "contract opportunity", "council", "nhs trust", "academy trust")):
        is_tender = True

    if is_tender and (lead.email_info.is_consumer_provider or "whatsapp" in combined_desc or "message me" in combined_desc):
        result_dict["qualification_status"] = "suspected_tender_broker"
        result_dict["is_verified_match"] = False
        result_dict["confidence_score"] = min(result_dict.get("confidence_score", 0), 50)
        reasons = result_dict.get("reasoning", "")
        if "tender broker" not in reasons.lower():
            result_dict["reasoning"] = f"{reasons} [Public-sector tender inquiry submitted via personal contact/broker solicitation; flagged as suspected_tender_broker]."

    # 10. Strict Confidence & Verification Caps
    matched_biz = result_dict.get("matched_business_name")
    is_biz_absent = not matched_biz or str(matched_biz).strip().lower() in ("none", "null", "")

    has_personal_profile = False
    p_linkedin = result_dict.get("person_linkedin_url")
    p_insta = result_dict.get("instagram_profile")
    if p_linkedin or p_insta:
        has_personal_profile = True
    else:
        for s in cleaned_sources:
            s_url = s.get("url", "").lower()
            s_type = s.get("source_type", "")
            if s_type in ("linkedin", "instagram", "facebook") or "linkedin.com/in" in s_url or "instagram.com" in s_url:
                has_personal_profile = True
                break

    # Founder / Pre-Launch Person-First Resolution
    if is_biz_absent and has_personal_profile and cleaned_sources:
        corroborator_count = 0
        evidence_text = " ".join(result_dict.get("evidence") or []).lower()
        facts_text = " ".join([s.get("verified_facts", "") for s in cleaned_sources]).lower()
        combined_proof = f"{evidence_text} {facts_text} {str(result_dict.get('reasoning', '')).lower()}"

        # Corroborator (a): Geographic alignment (city or postcode)
        city_norm = (lead.city_string or "").split(",")[0].strip().lower()
        postcode_outcode = (lead.postcode or "").split()[0].strip().lower()
        if (city_norm and city_norm in combined_proof) or (postcode_outcode and postcode_outcode in combined_proof):
            corroborator_count += 1

        # Corroborator (b): Niche / Profession alignment
        niche_tags = (
            "dental", "microsuction", "ear care", "reiki", "jewellery", "jewelry", "rings", "wool",
            "car listing", "cars", "debut album", "album", "music", "author", "book", "writer",
            "founder", "owner", "director", "technician", "designer", "practitioner", "artist", "craft"
        )
        if any(tag in combined_proof for tag in niche_tags):
            corroborator_count += 1

        # Corroborator (c): Local mask plausibility
        if local_mask_name_plausible:
            corroborator_count += 1

        # Corroborator (d): Phone prefix match
        if phone_prefix_matched:
            corroborator_count += 1

        if corroborator_count >= 2:
            result_dict["is_verified_match"] = True
            result_dict["confidence_score"] = min(max(result_dict.get("confidence_score", 75), 80), 90)
            result_dict["qualification_status"] = "verified_pre_launch_founder"
            result_dict["person_match_verified"] = True
            if not result_dict.get("person_full_name") and lead.buyer_share_name:
                result_dict["person_full_name"] = lead.buyer_share_name
            result_dict["matched_business_name"] = f"{result_dict.get('person_full_name') or lead.buyer_share_name} (Pre-Launch Venture)"

    # Cap A: No business name matched AND no verified personal profile
    if (not result_dict.get("matched_business_name") or not result_dict.get("sources")) and result_dict.get("qualification_status") != "verified_pre_launch_founder":
        result_dict["is_verified_match"] = False
        result_dict["confidence_score"] = min(result_dict.get("confidence_score", 0), 40)
        if result_dict.get("qualification_status") not in ("suspected_tender_broker", "b2c_or_personal", "spam_or_low_intent"):
            result_dict["qualification_status"] = "unverified_low_signal"

    # Cap B: Custom corporate domain mask present, but matched domain violated the mask
    if (
        not lead.email_info.is_consumer_provider
        and lead.email_info.domain_name_length
        and not result_dict.get("domain_mask_matched")
        and not result_dict.get("email_matches_buyer_mask")
    ):
        result_dict["is_verified_match"] = False
        result_dict["confidence_score"] = min(result_dict.get("confidence_score", 0), 55)
        if result_dict.get("qualification_status") not in ("suspected_tender_broker", "b2c_or_personal", "spam_or_low_intent"):
            result_dict["qualification_status"] = "unverified_established_candidate"

    # 11. Qualification Status Finalization
    current_qs = result_dict.get("qualification_status")
    if not current_qs or current_qs not in (
        "verified_established_business",
        "verified_pre_launch_founder",
        "unverified_established_candidate",
        "qualified_new_venture",
        "suspected_tender_broker",
        "b2c_or_personal",
        "spam_or_low_intent",
        "unverified_low_signal",
    ):
        if result_dict.get("is_verified_match"):
            if lead.discovery_track == "pre_launch_founder":
                result_dict["qualification_status"] = "verified_pre_launch_founder"
            elif result_dict.get("company_number") or result_dict.get("active_directors"):
                result_dict["qualification_status"] = "verified_established_business"
            else:
                result_dict["qualification_status"] = "qualified_new_venture"
        else:
            if result_dict.get("matched_business_name") and result_dict.get("matched_business_name") not in ("None", "none"):
                result_dict["qualification_status"] = "unverified_established_candidate"
            else:
                result_dict["qualification_status"] = "unverified_low_signal"

    # 12. Person Match Verification Status
    result_dict["person_match_verified"] = bool(
        result_dict.get("is_verified_match")
        and (
            result_dict.get("qualification_status") == "verified_pre_launch_founder"
            or result_dict.get("person_full_name")
            or result_dict.get("person_linkedin_url")
        )
    )

    # 13. Determine Highest-Priority Viable Outreach Channel
    # Priority order: email -> phone -> linkedin_dm -> instagram_dm -> facebook_dm -> bark_only
    best_chan = "bark_only"
    best_target = None

    # Priority 1: Email
    valid_email = None
    for em in (result_dict.get("person_direct_email"), result_dict.get("discovered_email"), result_dict.get("company_general_email")):
        if em and not any(c in str(em) for c in ("*", "•")) and "@" in str(em):
            valid_email = str(em).strip()
            break

    # Priority 2: Phone
    valid_phone = None
    for ph in (result_dict.get("person_direct_phone"), result_dict.get("discovered_phone"), result_dict.get("company_general_phone")):
        if ph and not any(c in str(ph) for c in ("*", "•")) and len(re.sub(r"\D", "", str(ph))) >= 7:
            valid_phone = str(ph).strip()
            break

    # Priority 3: LinkedIn
    valid_linkedin = result_dict.get("person_linkedin_url") or result_dict.get("linkedin_profile")
    if valid_linkedin and not valid_linkedin.startswith("http"):
        valid_linkedin = f"https://{valid_linkedin}"

    # Priority 4: Instagram
    valid_instagram = result_dict.get("instagram_profile")
    if valid_instagram and not valid_instagram.startswith("http"):
        valid_instagram = f"https://{valid_instagram}"

    # Priority 5: Facebook
    valid_facebook = None
    for p in result_dict.get("other_profiles") or []:
        if isinstance(p, str) and "facebook.com" in p.lower():
            valid_facebook = p.strip()
            break
    if not valid_facebook:
        for s in cleaned_sources:
            if s.get("source_type") == "facebook" or "facebook.com" in s.get("url", "").lower():
                valid_facebook = s["url"]
                break

    if valid_email:
        best_chan = "email"
        best_target = valid_email
    elif valid_phone:
        best_chan = "phone"
        best_target = valid_phone
    elif valid_linkedin:
        best_chan = "linkedin_dm"
        best_target = valid_linkedin
    elif valid_instagram:
        best_chan = "instagram_dm"
        best_target = valid_instagram
    elif valid_facebook:
        best_chan = "facebook_dm"
        best_target = valid_facebook
    else:
        best_chan = "bark_only"
        best_target = None

    result_dict["best_outreach_channel"] = best_chan
    result_dict["best_outreach_target"] = best_target

    # Return strictly validated JudgedLeadOutput model
    return JudgedLeadOutput.model_validate(result_dict)
