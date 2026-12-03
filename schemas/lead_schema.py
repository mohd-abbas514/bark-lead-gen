from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator


class EmailMaskInfo(BaseModel):
    """Deterministic breakdown of Bark's masked email string."""
    raw_email: Optional[str] = None
    is_consumer_provider: bool = Field(
        default=True,
        description="True if domain matches consumer provider (e.g. gmail.com, hotmail.co.uk, btinternet.com, etc.)",
    )
    consumer_provider: Optional[str] = Field(
        default=None,
        description="Specific recognized consumer domain provider (e.g. hotmail.co.uk, gmail.com, btinternet.com)",
    )
    domain_first_char: Optional[str] = None
    domain_last_char: Optional[str] = None
    domain_name_length: Optional[int] = Field(
        None,
        description="Exact character count of the domain part before the final dot in Bark (e.g., s*****k.com -> 7)",
    )
    detected_root_domain_length: Optional[int] = Field(
        None,
        description="Root domain character count excluding multi-part TLD suffixes like .co.uk",
    )
    root_starts_with: Optional[str] = Field(
        None,
        description="First character of the root domain",
    )
    root_ends_with: Optional[str] = Field(
        None,
        description="Last character of the root domain (only known for single-part TLDs like .com, .org; None for multi-part like .co.uk)",
    )
    detected_tld: Optional[str] = Field(
        None,
        description="Normalized full TLD such as co.uk, org.uk, ac.uk, gov.uk, com, org, net",
    )
    tld: Optional[str] = Field(None, description="Final top-level domain segment (uk, com, org, edu, etc.)")
    is_academic: bool = Field(default=False, description="Flagged true if academic/university domain (.ac.uk, .edu)")
    is_government: bool = Field(default=False, description="Flagged true if public/government domain (.gov.uk, .gov)")

    # Local-part mask attributes (e.g., j*****************s@o*****k.com)
    local_first_char: Optional[str] = None
    local_last_char: Optional[str] = None
    local_exact_length: Optional[int] = None
    local_has_mask: bool = False


class CleanedLeadInput(BaseModel):
    """Output of Stage 0 (Pre-Parser): normalized, noise-free lead ready for agents."""
    project_id: int
    buyer_user_id: Optional[int] = None
    buyer_share_name: Optional[str] = None
    email_info: EmailMaskInfo
    phone_prefix: Optional[str] = None
    phone_type: Optional[str] = None
    phone_area_code: Optional[str] = None
    raw_phone: Optional[str] = None
    city_string: Optional[str] = None
    postcode: Optional[str] = None
    country: Optional[str] = None
    project_title: Optional[str] = None
    project_detail: str = ""
    full_description: Optional[str] = Field(
        None,
        description="Synthesized comprehensive description combining project_detail and custom form questions",
    )
    business_scale: Optional[str] = Field(
        None,
        description="Stated business size, organisation scale, or employee count (e.g. 10 - 29 employees, over 50 employees)",
    )
    budget: Optional[str] = Field(
        None,
        description="Stated budget or budget range (e.g. £1,000 - £1,999)",
    )
    is_new_website_build: bool = Field(
        default=False,
        description="True if the inquiry is for creating a brand-new website rather than modifying an existing one",
    )
    custom_fields: Dict[str, str] = Field(default_factory=dict)
    unmasked_urls: List[str] = Field(default_factory=list, description="Unmasked URLs discovered in text fields")
    obfuscated_contacts: List[str] = Field(default_factory=list, description="Obfuscated emails/phones extracted from text")
    attached_images: List[str] = Field(default_factory=list, description="Image URLs attached to the project")
    enrichability_score: int = Field(default=50, ge=0, le=100, description="Deterministic pre-enrichment viability score")
    is_tender_opportunity: bool = Field(default=False, description="True if project is a public-sector tender contract")
    discovery_track: Literal["established_business", "pre_launch_founder", "skipped"] = Field(
        default="established_business",
        description="Routing track: established_business (Track A), pre_launch_founder (Track B), or skipped",
    )
    signal_tier: Literal["high", "medium", "low_signal_skip"] = "medium"
    skip_reason: Optional[str] = None
    posted_since: Optional[str] = None


class ExtractedClues(BaseModel):
    """Output of Stage 1 (Extractor Agent): structured search clues."""
    contact_first_name: Optional[str] = Field(None, description="Buyer's first/share name")
    explicit_entity_names: List[str] = Field(
        default_factory=list,
        description="Any business, organization, or brand names explicitly written in the text",
    )
    domain_constraint_summary: Optional[str] = Field(
        None,
        description="Human-readable rule if custom domain exists, e.g. '18-char .co.uk domain starting with e'",
    )
    location_anchors: List[str] = Field(
        default_factory=list,
        description="City, county, postcode, and country anchors",
    )
    industry: Optional[str] = Field(None, description="Buyer's real industry/vertical (NOT the service they are buying)")
    company_size: Optional[str] = Field(None, description="Employee count or organization scale")
    budget_range: Optional[str] = Field(None, description="Stated project budget")
    current_platform_or_url_clues: Optional[str] = Field(
        None,
        description="Existing website platform or URLs mined directly from fields",
    )
    unmasked_urls: List[str] = Field(
        default_factory=list,
        description="Unmasked URLs extracted directly from custom fields or project detail",
    )
    project_scope_keywords: List[str] = Field(
        default_factory=list,
        description="Specific products, services, or niche offerings described by buyer",
    )
    search_queries: List[str] = Field(
        default_factory=list,
        description="Targeted search queries avoiding service keywords and ambiguous name collisions",
    )
    is_tender_opportunity: bool = Field(
        default=False,
        description="True if lead references public-sector tender, council, NHS, or government contract",
    )
    tender_agency_or_client: Optional[str] = Field(
        None,
        description="Named public body if tender, e.g. 'British Business Bank Plc' or 'Truro & Penwith Academy Trust'",
    )
    # Track B: Person-First / Pre-Launch Clues
    extracted_full_names: List[str] = Field(
        default_factory=list,
        description="Any full name, author pen name, or alias explicitly mentioned in project detail",
    )
    proposed_brand_names: List[str] = Field(
        default_factory=list,
        description="Proposed or pre-launch brand, project, book, album, or venture name",
    )
    likely_current_professions: List[str] = Field(
        default_factory=list,
        description="2-5 realistic current or prior job titles the founder likely lists on LinkedIn/CV bios",
    )
    target_platforms: List[str] = Field(
        default_factory=list,
        description="Prioritized creator/social platforms for the niche (LinkedIn, Instagram, TikTok, Etsy, etc.)",
    )


class CandidateLead(BaseModel):
    """Represents a candidate company or organization uncovered during discovery."""
    entity_name: str = Field(..., description="Official business or organization name")
    website_url: Optional[str] = Field(None, description="Official website URL")
    linkedin_url: Optional[str] = Field(None, description="LinkedIn company or founder URL")
    instagram_url: Optional[str] = Field(None, description="Instagram profile URL")
    other_profiles: List[str] = Field(default_factory=list, description="Facebook, directory, or registry URLs")
    supporting_snippets: List[str] = Field(default_factory=list, description="Key search/page facts supporting this match")


class SourceReference(BaseModel):
    url: str = Field(..., description="Exact URL of the source page or profile")
    source_type: Literal[
        "official_website",
        "contact_page",
        "linkedin",
        "facebook",
        "instagram",
        "companies_house",
        "charity_commission",
        "directory",
        "news_or_other",
    ] = Field(..., description="Category of the source")
    verified_facts: str = Field(
        ...,
        description="Specific facts confirmed by this URL",
    )


class JudgedLeadOutput(BaseModel):
    project_id: int
    buyer_name: Optional[str] = Field(default=None, description="Buyer name from the lead")
    masked_email: Optional[str] = Field(default=None, description="Original masked email from the lead")
    phone_area_code: Optional[str] = Field(default=None, description="Original phone area code or prefix")
    phone_prefix: Optional[str] = Field(default=None, description="Normalized phone prefix for validation")
    matched_business_name: Optional[str] = Field(default=None, description="Best verified real-world entity name")
    company_number: Optional[str] = Field(default=None, description="Official UK Companies House or corporate registration number")
    registered_office_address: Optional[str] = Field(default=None, description="Official legal registered office address")
    active_directors: List[Any] = Field(default_factory=list, description="Verified active company directors / officers")
    buyer_relationship_to_entity: Literal[
        "owner_or_executive",
        "employee_or_staff",
        "student_or_member",
        "unknown",
        "none",
    ] = Field(
        default="unknown",
        description="Buyer's verified relationship to matched_business_name",
    )
    # Verified Individual Decision-Maker / Person Contact
    person_full_name: Optional[str] = Field(default=None, description="Full verified personal name of the buyer, founder, or director")
    org_primary_contact_name: Optional[str] = Field(default=None, description="Primary organization contact if different from buyer")
    person_job_title: Optional[str] = Field(default=None, description="Job title or role of the buyer (e.g., Director, Founder, Trustee, Owner)")
    person_direct_email: Optional[str] = Field(default=None, description="Direct personal or corporate email belonging specifically to this person")
    person_direct_phone: Optional[str] = Field(default=None, description="Direct personal line or mobile (07xxx) belonging to this person")
    person_linkedin_url: Optional[str] = Field(default=None, description="Personal LinkedIn profile URL (linkedin.com/in/...)")

    # Company / Organization General Contact
    company_general_email: Optional[str] = Field(default=None, description="General organization email (info@..., hello@..., contact@...)")
    company_general_phone: Optional[str] = Field(default=None, description="Main company switchboard, central office phone, or landline")

    # Primary Contact
    official_website: Optional[str] = Field(default=None, description="Verified official website URL")
    discovered_email: Optional[str] = Field(
        default=None,
        description="Publicly listed email. Prioritizes person_direct_email if found; falls back to company_general_email",
    )
    email_belongs_to: Literal["buyer_individual", "organization_general", "department", "none"] = Field(
        default="none",
        description="Whether discovered_email belongs to the buyer, a department, or the general organization",
    )
    email_matches_buyer_mask: bool = Field(
        default=False,
        description="True ONLY if discovered_email matches BOTH the local-part mask and domain mask",
    )
    email_source_url: Optional[str] = Field(
        default=None,
        description="Exact URL where discovered_email was found",
    )
    discovered_phone: Optional[str] = Field(
        default=None,
        description="Publicly listed phone number matching the region/area code",
    )
    phone_belongs_to: Literal["buyer_individual", "organization_general", "department", "none"] = Field(
        default="none",
        description="Whether discovered_phone is the buyer's direct line, a department line, or the organization's main line",
    )
    phone_source_url: Optional[str] = Field(
        default=None,
        description="Exact URL where discovered_phone was found",
    )
    linkedin_profile: Optional[str] = Field(default=None, description="Verified LinkedIn company or decision-maker URL")
    instagram_profile: Optional[str] = Field(default=None, description="Verified Instagram URL")
    other_profiles: List[str] = Field(default_factory=list, description="Other relevant public profiles")
    confidence_score: int = Field(..., ge=0, le=100, description="Confidence score from 0 to 100")
    is_verified_match: bool = Field(..., description="True only if confidence_score >= threshold and evidence is solid")
    domain_mask_matched: bool = Field(default=False, description="True if official_website domain matches non-consumer email mask")
    evidence: List[str] = Field(default_factory=list, description="Concrete factual points with inline source URLs")
    reasoning: str = Field(default="", description="Concise explanation of why this entity was selected or rejected")
    sources: List[SourceReference] = Field(
        default_factory=list,
        description="Complete deduplicated list of all source URLs supporting the match, contact details, and profiles",
    )
    runner_up_candidates: List[CandidateLead] = Field(default_factory=list, description="Up to 2 alternative candidates")
    lead_category: Optional[str] = Field(default=None, description="Service category (e.g., Web Design, Web Development)")
    city: Optional[str] = Field(default=None, description="City and region/postal code")
    budget: Optional[str] = Field(default=None, description="Stated project budget")
    project_detail: Optional[str] = Field(default=None, description="Project detail description")
    full_description: Optional[str] = Field(default=None, description="Synthesized full project description")
    discovery_track: Literal["established_business", "pre_launch_founder", "skipped"] = Field(
        default="established_business",
        description="Routing track: established_business (Track A), pre_launch_founder (Track B), or skipped",
    )
    person_match_verified: bool = Field(
        default=False,
        description="True if individual founder or decision-maker identity was corroborated",
    )
    local_mask_name_plausible: bool = Field(
        default=False,
        description="True if masked email local-part length and boundary chars match the candidate person's name",
    )
    best_outreach_channel: Literal[
        "email",
        "phone",
        "linkedin_dm",
        "instagram_dm",
        "facebook_dm",
        "bark_only",
    ] = Field(
        default="bark_only",
        description="Highest-priority viable verified outreach channel",
    )
    best_outreach_target: Optional[str] = Field(
        default=None,
        description="Specific target contact for best_outreach_channel (e.g. direct email address, direct phone, profile URL)",
    )
    qualification_status: Literal[
        "verified_established_business",
        "verified_pre_launch_founder",
        "unverified_established_candidate",
        "qualified_new_venture",
        "suspected_tender_broker",
        "b2c_or_personal",
        "spam_or_low_intent",
        "unverified_low_signal",
    ] = Field(
        default="unverified_low_signal",
        description="Standardized lead qualification category",
    )

    @model_validator(mode="before")
    @classmethod
    def clean_and_normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        # 1. Reject / nullify any email containing '*' or '•'
        for k in ("discovered_email", "person_direct_email", "company_general_email"):
            val = data.get(k)
            if val and any(char in str(val) for char in ("*", "•")):
                data[k] = None

        # 2. Never copy masked_email into discovered_email
        masked = str(data.get("masked_email") or "")
        if data.get("discovered_email") and data.get("discovered_email") == masked:
            data["discovered_email"] = None

        # 3. Clean string lists or empty homepage URLs inside sources
        raw_sources = data.get("sources") or []
        clean_sources = []
        for s in raw_sources:
            if isinstance(s, dict) and s.get("url"):
                url = s["url"].strip()
                if url and not url.endswith("://") and url != "None":
                    clean_sources.append(s)
            elif isinstance(s, SourceReference):
                clean_sources.append(s)
        data["sources"] = clean_sources

        # 4. Normalize qualification status if string is slightly off
        qs = str(data.get("qualification_status") or "").lower().strip()
        valid_qs = {
            "verified_established_business",
            "verified_pre_launch_founder",
            "unverified_established_candidate",
            "qualified_new_venture",
            "suspected_tender_broker",
            "b2c_or_personal",
            "spam_or_low_intent",
            "unverified_low_signal",
        }
        if qs not in valid_qs:
            # Map legacy or approximate values
            if "tender" in qs or "broker" in qs:
                data["qualification_status"] = "suspected_tender_broker"
            elif "founder" in qs or "pre_launch" in qs or "pre-launch" in qs:
                data["qualification_status"] = "verified_pre_launch_founder"
            elif "venture" in qs or "sole_trader" in qs:
                data["qualification_status"] = "qualified_new_venture"
            elif "established" in qs and data.get("is_verified_match"):
                data["qualification_status"] = "verified_established_business"
            elif "established" in qs:
                data["qualification_status"] = "unverified_established_candidate"
            elif "b2c" in qs or "personal" in qs:
                data["qualification_status"] = "b2c_or_personal"
            elif "spam" in qs:
                data["qualification_status"] = "spam_or_low_intent"
            else:
                data["qualification_status"] = "unverified_low_signal"

        return data
