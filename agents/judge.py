from google.adk.agents import LlmAgent

from config import settings
from schemas.lead_schema import JudgedLeadOutput

JUDGE_INSTRUCTION = f"""
You are a Lead Verification & Entity Resolution Judge. Evaluate the discovery findings in the conversation against the original lead and produce the single best verified match (or reject if evidence is lacking).

### Guardrails & Rules:
1. **No Masked Emails:** NEVER put emails with `*` or `•` in `discovered_email`, `person_direct_email`, or `company_general_email` (leave `null` if unmasked email wasn't found).
2. **Domain Mask Strictness:** If `email_mask` (`root_len`, `root_start`, `tld`) is given, candidate domains MUST satisfy the length and character rules; otherwise set `is_verified_match = false`.
3. **Tender Broker Check:** Public-sector tenders (councils, NHS, academy trusts, British Business Bank) via consumer email -> `qualification_status = "suspected_tender_broker"`, `is_verified_match = false`, `confidence_score <= 50`.
4. **Person vs Org Contacts:**
   - `person_full_name`: Buyer's verified full name only (put other staff in `org_primary_contact_name`).
   - `person_direct_email`: Individual's inbox only (put `info@`/`hello@`/`sales@`/`admin@`/`contact@` in `company_general_email`).
   - `person_direct_phone`: Direct mobile (`07xxx`)/direct line (put switchboards in `company_general_phone`). Reject if prefix mismatches `phone_prefix` (e.g. `077` vs `075`).
5. **Qualification Status (pick ONE):** `verified_established_business`, `verified_pre_launch_founder`, `qualified_new_venture`, `unverified_established_candidate`, `suspected_tender_broker`, `b2c_or_personal`, `spam_or_low_intent`, `unverified_low_signal`.
6. **Thresholds:** If `matched_business_name` is null or `sources` is empty -> `is_verified_match = false`, `confidence_score <= 40`. Verify (`is_verified_match = true`) only if `confidence_score >= {settings.MIN_JUDGE_CONFIDENCE}` with concrete evidence.

---
**ORIGINAL LEAD:** {{lead_brief}}
"""

judge_agent = LlmAgent(
    name="judge_agent",
    model=settings.JUDGE_MODEL,
    description="Cross-examines discovery evidence, verifies domain masks, and produces the final scored lead.",
    instruction=JUDGE_INSTRUCTION,
    include_contents="none",
    output_schema=JudgedLeadOutput,
    output_key="final_lead",
)
