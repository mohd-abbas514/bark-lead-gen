import json
from pathlib import Path
import unittest

from schemas.lead_schema import CleanedLeadInput, JudgedLeadOutput
from tools.judge_guardrails import apply_deterministic_guardrails
from tools.parser_tool import (
    check_person_local_mask_plausibility,
    classify_discovery_track,
    clean_text,
    extract_names_from_text,
    extract_phone_info,
    extract_unmasked_urls_and_contacts,
    is_gibberish_or_empty,
    is_rare_or_distinctive_name,
    normalize_single_lead,
    parse_masked_email,
)
from tools.companies_house_tool import _matches_location
from tools.search_tool import (
    _normalize_dedup_url,
    assign_source_type,
    distill_extracted_page,
    distill_search_snippet,
    verify_domain_against_mask,
    verify_email_against_mask,
    verify_phone_against_prefix,
)
from tools.state_store import LeadStateStore


class TestLeadPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        input_path = Path("data/input/scraped_all_leads.json")
        if input_path.exists():
            cls.raw_input = json.loads(input_path.read_text(encoding="utf-8"))
            cls.by_id = {item.get("project_id"): item for item in cls.raw_input}
        else:
            cls.raw_input = []
            cls.by_id = {}

        output_path = Path("data/output/enriched_leads.json")
        if output_path.exists():
            cls.enriched = json.loads(output_path.read_text(encoding="utf-8"))
            cls.enriched_by_id = {item.get("project_id"): item for item in cls.enriched}
        else:
            cls.enriched = []
            cls.enriched_by_id = {}

    # --- 1. Mask Decoding Tests ---
    def test_mask_decoding_co_uk(self):
        # 57795834: s****e@e******************o.uk (envisage-planning.co.uk -> 17 chars root)
        mask_info = parse_masked_email("s****e@e******************o.uk")
        self.assertFalse(mask_info.is_consumer_provider)
        self.assertEqual(mask_info.detected_tld, "co.uk")
        self.assertEqual(mask_info.detected_root_domain_length, 17)
        self.assertEqual(mask_info.root_starts_with, "e")
        self.assertIsNone(mask_info.root_ends_with)
        self.assertEqual(mask_info.local_first_char, "s")
        self.assertEqual(mask_info.local_last_char, "e")
        self.assertEqual(mask_info.local_exact_length, 6)

        # 57796555: I**O@E*****************O.UK (elizabethwallace.co.uk -> 16 chars root)
        mask_info_2 = parse_masked_email("I**O@E*****************O.UK")
        self.assertFalse(mask_info_2.is_consumer_provider)
        self.assertEqual(mask_info_2.detected_tld, "co.uk")
        self.assertEqual(mask_info_2.detected_root_domain_length, 16)
        self.assertEqual(mask_info_2.root_starts_with, "e")

        # 57779678: s********o@m*****o.uk
        mask_info_3 = parse_masked_email("s********o@m*****o.uk")
        self.assertFalse(mask_info_3.is_consumer_provider)
        self.assertEqual(mask_info_3.detected_tld, "co.uk")
        self.assertEqual(mask_info_3.detected_root_domain_length, 4)

        # 57799125: n**l@b*********************o.uk
        mask_info_4 = parse_masked_email("n**l@b*********************o.uk")
        self.assertFalse(mask_info_4.is_consumer_provider)
        self.assertEqual(mask_info_4.detected_tld, "co.uk")
        self.assertEqual(mask_info_4.detected_root_domain_length, 20)

    def test_mask_decoding_ac_uk(self):
        # 57798441: 1******1@b********c.uk (academic .ac.uk)
        mask_info = parse_masked_email("1******1@b********c.uk")
        self.assertFalse(mask_info.is_consumer_provider)
        self.assertEqual(mask_info.detected_tld, "ac.uk")
        self.assertEqual(mask_info.detected_root_domain_length, 7)
        self.assertTrue(mask_info.is_academic)

    def test_mask_decoding_org_uk(self):
        # 57646231: t*************n@s******g.uk (.org.uk)
        mask_info = parse_masked_email("t*************n@s******g.uk")
        self.assertFalse(mask_info.is_consumer_provider)
        self.assertEqual(mask_info.detected_tld, "org.uk")
        self.assertEqual(mask_info.detected_root_domain_length, 4)

    def test_consumer_domains(self):
        # btinternet.com (b********t.com)
        m_bt = parse_masked_email("user@b********t.com")
        self.assertTrue(m_bt.is_consumer_provider)
        self.assertEqual(m_bt.consumer_provider, "btinternet.com")

        # hotmail.co.uk (h********o.uk)
        m_hot = parse_masked_email("c*******i@h********o.uk")
        self.assertTrue(m_hot.is_consumer_provider)
        self.assertEqual(m_hot.consumer_provider, "hotmail.co.uk")

        # yahoo.co.uk (y******o.uk)
        m_yah = parse_masked_email("user@y******o.uk")
        self.assertTrue(m_yah.is_consumer_provider)
        self.assertEqual(m_yah.consumer_provider, "yahoo.co.uk")

        # googlemail.com (g********l.com)
        m_goog = parse_masked_email("user@g********l.com")
        self.assertTrue(m_goog.is_consumer_provider)
        self.assertEqual(m_goog.consumer_provider, "googlemail.com")

        # protonmail.com (p********l.com)
        m_pro = parse_masked_email("user@p********l.com")
        self.assertTrue(m_pro.is_consumer_provider)
        self.assertEqual(m_pro.consumer_provider, "protonmail.com")

    # --- 2. Unmasked URL & Obfuscated Contact Extraction ---
    def test_unmasked_url_extraction(self):
        # 57762120: blackpunchko.co.uk in custom_fields and summary
        raw = self.by_id.get(57762120)
        self.assertIsNotNone(raw)
        lead = normalize_single_lead(raw)
        self.assertIn("https://www.blackpunchko.co.uk", lead.unmasked_urls)
        self.assertEqual(lead.signal_tier, "high")

    def test_obfuscated_email_extraction(self):
        # 57745216: merlin/joyce/018/@gmail./com
        raw = self.by_id.get(57745216)
        self.assertIsNotNone(raw)
        lead = normalize_single_lead(raw)
        self.assertIn("merlinjoyce018@gmail.com", lead.obfuscated_contacts)
        self.assertTrue(lead.is_tender_opportunity)

    def test_html_unescaping(self):
        double_encoded = "Truro &amp;amp; Penwith Academy Trust / I&#039;m not sure"
        cleaned = clean_text(double_encoded)
        self.assertEqual(cleaned, "Truro & Penwith Academy Trust / I'm not sure")

    def test_phone_prefix_extraction(self):
        prefix1, p_type1, _ = extract_phone_info("078** ******")
        self.assertEqual(prefix1, "078")
        self.assertEqual(p_type1, "uk_mobile")

        prefix2, p_type2, _ = extract_phone_info("+44 752 123 456")
        self.assertEqual(prefix2, "0752")
        self.assertEqual(p_type2, "uk_mobile")

        prefix3, p_type3, _ = extract_phone_info("0044 789 123 456")
        self.assertEqual(prefix3, "0789")
        self.assertNotEqual(prefix3, "004")

        prefix4, p_type4, _ = extract_phone_info("015** ******")
        self.assertEqual(prefix4, "015")
        self.assertEqual(p_type4, "uk_landline")

    # --- 3. Triage Gate Skipping & Deduplication ---
    def test_triage_skips(self):
        # 57789826: B2C CV Writing -> low_signal_skip
        raw_b2c = self.by_id.get(57789826)
        self.assertIsNotNone(raw_b2c)
        l_b2c = normalize_single_lead(raw_b2c)
        self.assertEqual(l_b2c.signal_tier, "low_signal_skip")
        self.assertIn("CV Writing", l_b2c.skip_reason)

        # 57784068: spam "ham snadwhich" -> low_signal_skip
        raw_spam1 = self.by_id.get(57784068)
        self.assertIsNotNone(raw_spam1)
        l_spam1 = normalize_single_lead(raw_spam1)
        self.assertEqual(l_spam1.signal_tier, "low_signal_skip")

        # 57706788: spam "hgggh" -> low_signal_skip
        raw_spam2 = self.by_id.get(57706788)
        self.assertIsNotNone(raw_spam2)
        l_spam2 = normalize_single_lead(raw_spam2)
        self.assertEqual(l_spam2.signal_tier, "low_signal_skip")

        # 57753047: "Not hiring anyone" -> low_signal_skip
        raw_nh = self.by_id.get(57753047)
        self.assertIsNotNone(raw_nh)
        l_nh = normalize_single_lead(raw_nh)
        self.assertEqual(l_nh.signal_tier, "low_signal_skip")
        self.assertIn("Not hiring anyone", l_nh.skip_reason)

    def test_buyer_deduplication(self):
        # 57784579 and 57784308: both Shane (user 37114817)
        raw1 = self.by_id.get(57784579)
        raw2 = self.by_id.get(57784308)
        self.assertIsNotNone(raw1)
        self.assertIsNotNone(raw2)
        self.assertEqual(raw1.get("buyer_user_id"), raw2.get("buyer_user_id"))

    # --- 4. Judge Deterministic Guardrails Tests ---
    def test_guardrails_block_masked_emails(self):
        # 57815916: masked email was incorrectly copied as discovered_email
        raw = self.by_id.get(57815916)
        lead = normalize_single_lead(raw)
        mock_output = {
            "project_id": 57815916,
            "matched_business_name": "None",
            "discovered_email": "f***********8@icloud.com",
            "confidence_score": 95,
            "is_verified_match": True,
            "sources": [],
        }
        guarded = apply_deterministic_guardrails(mock_output, lead)
        self.assertIsNone(guarded.discovered_email)
        self.assertFalse(guarded.is_verified_match)
        self.assertLessEqual(guarded.confidence_score, 40)

        # 57786459: masked email was copied as discovered_email
        raw2 = self.by_id.get(57786459)
        lead2 = normalize_single_lead(raw2)
        mock_output2 = {
            "project_id": 57786459,
            "matched_business_name": "None",
            "discovered_email": "j*********1@g***l.com",
            "confidence_score": 95,
            "is_verified_match": True,
            "sources": [],
        }
        guarded2 = apply_deterministic_guardrails(mock_output2, lead2)
        self.assertIsNone(guarded2.discovered_email)
        self.assertFalse(guarded2.is_verified_match)

    def test_guardrails_block_domain_mask_mismatch(self):
        # 57744762: a******s@e************s.uk was matched with PVS Decking (pvs.co.uk)
        raw = {
            "project_id": 57744762,
            "buyer_share_name": "Anya",
            "buyer_email": "a******s@e************s.uk",
            "buyer_telephone": "01493 440 331",
            "project_title": "Web Design",
            "project_detail": "Decking business",
            "custom_fields": [],
        }
        lead = normalize_single_lead(raw)
        self.assertFalse(lead.email_info.is_consumer_provider)
        self.assertEqual(lead.email_info.domain_name_length, 14)

        # Mismatch test: pvs.co.uk vs 14-char domain starting with e
        mock_output = {
            "project_id": 57744762,
            "matched_business_name": "PVS Decking & Hot Tubs",
            "official_website": "https://www.pvs.co.uk",
            "confidence_score": 85,
            "is_verified_match": True,
            "sources": [{"url": "https://www.pvs.co.uk", "source_type": "official_website", "verified_facts": "Site"}],
        }
        guarded = apply_deterministic_guardrails(mock_output, lead)
        self.assertFalse(guarded.domain_mask_matched)
        self.assertFalse(guarded.is_verified_match)
        self.assertLessEqual(guarded.confidence_score, 55)

    def test_guardrails_phone_prefix_validation(self):
        # 57790497: buyer phone is 077********, discovered phone was 07503572810
        raw = self.by_id.get(57790497)
        lead = normalize_single_lead(raw)
        self.assertEqual(lead.phone_prefix, "077")

        mock_output = {
            "project_id": 57790497,
            "matched_business_name": "Zulkodor Ali (Sole Trader)",
            "discovered_phone": "07503572810",
            "phone_belongs_to": "buyer_individual",
            "confidence_score": 75,
            "is_verified_match": True,
            "sources": [{"url": "https://example.com", "source_type": "directory", "verified_facts": "Phone"}],
        }
        guarded = apply_deterministic_guardrails(mock_output, lead)
        self.assertNotEqual(guarded.phone_belongs_to, "buyer_individual")
        self.assertLessEqual(guarded.confidence_score, 65)

    def test_guardrails_flag_tender_brokers(self):
        # 57745216: British Business Bank £3.5M tender
        raw = self.by_id.get(57745216)
        lead = normalize_single_lead(raw)
        self.assertTrue(lead.is_tender_opportunity)

        mock_output = {
            "project_id": 57745216,
            "matched_business_name": "British Business Bank Plc",
            "confidence_score": 95,
            "is_verified_match": True,
            "sources": [{"url": "https://www.british-business-bank.co.uk", "source_type": "official_website", "verified_facts": "Gov bank"}],
        }
        guarded = apply_deterministic_guardrails(mock_output, lead)
        self.assertEqual(guarded.qualification_status, "suspected_tender_broker")
        self.assertFalse(guarded.is_verified_match)
        self.assertLessEqual(guarded.confidence_score, 50)

        # 57798591: Truro & Penwith Academy Trust £300,000 tender via consumer email & WhatsApp
        raw2 = self.by_id.get(57798591)
        lead2 = normalize_single_lead(raw2)
        self.assertTrue(lead2.is_tender_opportunity)

        mock_output2 = {
            "project_id": 57798591,
            "matched_business_name": "Truro & Penwith Academy Trust",
            "confidence_score": 95,
            "is_verified_match": True,
            "sources": [{"url": "https://www.tpacademytrust.org", "source_type": "official_website", "verified_facts": "Trust"}],
        }
        guarded2 = apply_deterministic_guardrails(mock_output2, lead2)
        self.assertEqual(guarded2.qualification_status, "suspected_tender_broker")
        self.assertFalse(guarded2.is_verified_match)

        # 57737927: Derry City Council £45k tender
        raw3 = self.by_id.get(57737927)
        lead3 = normalize_single_lead(raw3)
        self.assertTrue(lead3.is_tender_opportunity)

        mock_output3 = {
            "project_id": 57737927,
            "matched_business_name": "Derry City and Strabane District Council",
            "confidence_score": 90,
            "is_verified_match": True,
            "sources": [{"url": "https://www.derrystrabane.com", "source_type": "official_website", "verified_facts": "Council"}],
        }
        guarded3 = apply_deterministic_guardrails(mock_output3, lead3)
        self.assertEqual(guarded3.qualification_status, "suspected_tender_broker")
        self.assertFalse(guarded3.is_verified_match)

    # --- 5. Track A vs Track B Classification Tests ---
    def test_track_classification_and_routing(self):
        # Track A: Established business with unmasked URL (57762120 Black)
        raw_a = self.by_id.get(57762120)
        self.assertIsNotNone(raw_a)
        l_a = normalize_single_lead(raw_a)
        self.assertEqual(l_a.discovery_track, "established_business")

        # Track B: Pre-launch founder (57798216 Daisy Crone)
        raw_b1 = self.by_id.get(57798216)
        self.assertIsNotNone(raw_b1)
        l_b1 = normalize_single_lead(raw_b1)
        self.assertEqual(l_b1.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57732297 Madison - digital dental design)
        raw_b2 = self.by_id.get(57732297)
        self.assertIsNotNone(raw_b2)
        l_b2 = normalize_single_lead(raw_b2)
        self.assertEqual(l_b2.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57704318 Annette - mobile ear care & Reiki)
        raw_b3 = self.by_id.get(57704318)
        self.assertIsNotNone(raw_b3)
        l_b3 = normalize_single_lead(raw_b3)
        self.assertEqual(l_b3.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57783195 Vyyshnav - car listing platform)
        raw_b4 = self.by_id.get(57783195)
        self.assertIsNotNone(raw_b4)
        l_b4 = normalize_single_lead(raw_b4)
        self.assertEqual(l_b4.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57716078 Adrian - author A K Spackman)
        raw_b5 = self.by_id.get(57716078)
        self.assertIsNotNone(raw_b5)
        l_b5 = normalize_single_lead(raw_b5)
        self.assertEqual(l_b5.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57713451 Betül - wool online)
        raw_b6 = self.by_id.get(57713451)
        self.assertIsNotNone(raw_b6)
        l_b6 = normalize_single_lead(raw_b6)
        self.assertEqual(l_b6.discovery_track, "pre_launch_founder")

        # Track B: Pre-launch founder (57772149 Aislinn - debut album)
        raw_b7 = self.by_id.get(57772149)
        self.assertIsNotNone(raw_b7)
        l_b7 = normalize_single_lead(raw_b7)
        self.assertEqual(l_b7.discovery_track, "pre_launch_founder")

    # --- 6. Startup-Safe Triage Tests ---
    def test_startup_safe_triage_preserves_founder_leads(self):
        # 57780403: empty project_detail, but "Bowls club" in custom_fields -> high tier
        raw_bowls = self.by_id.get(57780403)
        self.assertIsNotNone(raw_bowls)
        l_bowls = normalize_single_lead(raw_bowls)
        self.assertIn(l_bowls.signal_tier, ("high", "medium"))

        # 57744169 and 57703288: attached image files -> must not be dropped as low_signal_skip
        raw_img1 = self.by_id.get(57744169)
        self.assertIsNotNone(raw_img1)
        l_img1 = normalize_single_lead(raw_img1)
        self.assertNotEqual(l_img1.signal_tier, "low_signal_skip")
        self.assertTrue(len(l_img1.attached_images) > 0)

        raw_img2 = self.by_id.get(57703288)
        self.assertIsNotNone(raw_img2)
        l_img2 = normalize_single_lead(raw_img2)
        self.assertNotEqual(l_img2.signal_tier, "low_signal_skip")
        self.assertTrue(len(l_img2.attached_images) > 0)

        # Rare name distinctiveness checks
        self.assertTrue(is_rare_or_distinctive_name("Vyyshnav"))
        self.assertTrue(is_rare_or_distinctive_name("Betül"))
        self.assertTrue(is_rare_or_distinctive_name("Aislinn"))
        self.assertTrue(is_rare_or_distinctive_name("Yewande"))
        self.assertTrue(is_rare_or_distinctive_name("Serhii-Andrii"))
        self.assertTrue(is_rare_or_distinctive_name("Preslee"))
        self.assertFalse(is_rare_or_distinctive_name("Daniel"))
        self.assertFalse(is_rare_or_distinctive_name("David"))

    # --- 7. Person Local-Part Mask Forensics Tests ---
    def test_person_local_mask_forensics(self):
        # 57798216: Daisy Crone on d********e@g***l.com (daisycrone -> 10 chars, starts d, ends e)
        m_daisy = parse_masked_email("d********e@g***l.com")
        self.assertTrue(check_person_local_mask_plausibility("Daisy Crone", "Daisy", m_daisy))

        # 57783195: Vyyshnav on v******v@g***l.com (vyyshnav -> 8 chars, starts v, ends v)
        m_vyy = parse_masked_email("v******v@g***l.com")
        self.assertTrue(check_person_local_mask_plausibility("Vyyshnav", "Vyyshnav", m_vyy))

        # 57716078: Adrian Spackman on a*************n@y******o.uk (adrian.spackman -> 15 chars, starts a, ends n)
        m_adrian = parse_masked_email("a*************n@y******o.uk")
        self.assertTrue(check_person_local_mask_plausibility("Adrian Spackman", "Adrian", m_adrian))

        # Negative test: completely different name should not match
        self.assertFalse(check_person_local_mask_plausibility("John Smith", "John", m_daisy))

    # --- 8. Plain .uk Raw Mask Domain Verification ---
    def test_plain_uk_domain_verification(self):
        # Plain .uk domain mask (e.g. 13 chars starting with e, ending with s)
        mask_13 = "a******s@e***********s.uk"
        self.assertTrue(verify_domain_against_mask("https://www.examplebrands.uk", mask_13))
        # Plain .uk brand ending in g (15 chars starting with e, ending with g)
        mask_15 = "a******s@e*************g.uk"
        self.assertTrue(verify_domain_against_mask("https://www.envisagedecking.uk", mask_15))
        # Multi-part .co.uk mask
        self.assertTrue(verify_domain_against_mask("https://www.envisage-planning.co.uk", "s****e@e******************o.uk"))
        # Mismatch
        self.assertFalse(verify_domain_against_mask("https://www.pvs.co.uk", mask_13))

    # --- 9. Judge Guardrails Person-First Founder Verification ---
    def test_judge_guardrails_person_first_founder_verification(self):
        # Founder lead: Madison (57732297) digital dental design, consumer email
        raw = self.by_id.get(57732297)
        lead = normalize_single_lead(raw)

        # Mock discovery output with personal LinkedIn profile and 2 corroborating facts
        mock_founder_output = {
            "project_id": 57732297,
            "matched_business_name": "None",
            "person_full_name": "Madison Smith",
            "person_job_title": "Dental Laboratory Technician",
            "person_linkedin_url": "https://www.linkedin.com/in/madison-dental-tech",
            "confidence_score": 85,
            "is_verified_match": False,  # Will be evaluated by guardrails
            "sources": [
                {
                    "url": "https://www.linkedin.com/in/madison-dental-tech",
                    "source_type": "linkedin",
                    "verified_facts": "Dental technician in dental design launching private digital CAD/CAM practice",
                }
            ],
            "evidence": ["Personal LinkedIn profile matches Madison dental technician CAD/CAM dental design"],
        }
        guarded = apply_deterministic_guardrails(mock_founder_output, lead)
        self.assertTrue(guarded.is_verified_match)
        self.assertEqual(guarded.qualification_status, "verified_pre_launch_founder")
        self.assertTrue(guarded.person_match_verified)
        self.assertEqual(guarded.best_outreach_channel, "linkedin_dm")
        self.assertEqual(guarded.best_outreach_target, "https://www.linkedin.com/in/madison-dental-tech")
        self.assertGreaterEqual(guarded.confidence_score, 80)
        self.assertLessEqual(guarded.confidence_score, 90)

        # Hard cap test: matched_business_name is None AND no personal profile in sources -> blocked
        raw_empty = self.by_id.get(57815916)
        lead_empty = normalize_single_lead(raw_empty)
        mock_zero_signal = {
            "project_id": 57815916,
            "matched_business_name": "None",
            "confidence_score": 80,
            "is_verified_match": True,
            "sources": [],
        }
        guarded_empty = apply_deterministic_guardrails(mock_zero_signal, lead_empty)
        self.assertFalse(guarded_empty.is_verified_match)
        self.assertLessEqual(guarded_empty.confidence_score, 40)
        self.assertEqual(guarded_empty.qualification_status, "unverified_low_signal")
        self.assertEqual(guarded_empty.best_outreach_channel, "bark_only")

    # --- 10. SQLite Dynamic Column Migration ---
    def test_sqlite_dynamic_column_migration(self):
        import shutil
        import tempfile
        import time

        tmp_dir = tempfile.mkdtemp()
        test_db = Path(tmp_dir) / "test_state.db"
        try:
            store = LeadStateStore(db_path=test_db)

            # Save lead result with founder track metadata
            store.save_lead_result(
                project_id=99999999,
                status="enriched",
                signal_tier="high",
                buyer_user_id=12345,
                result_payload={
                    "project_id": 99999999,
                    "matched_business_name": "Daisy Crone Bespoke",
                    "confidence_score": 88,
                    "discovery_track": "pre_launch_founder",
                    "person_match_verified": True,
                    "best_outreach_channel": "instagram_dm",
                    "best_outreach_target": "https://instagram.com/daisycrone",
                },
            )

            # Verify SQLite columns were persisted correctly
            conn = store._connect()
            row = conn.execute("SELECT * FROM processed_leads WHERE project_id = 99999999").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["discovery_track"], "pre_launch_founder")
            self.assertEqual(row["person_match_verified"], 1)
            self.assertEqual(row["best_outreach_channel"], "instagram_dm")
            self.assertEqual(row["best_outreach_target"], "https://instagram.com/daisycrone")
            conn.close()
        finally:
            time.sleep(0.05)
            shutil.rmtree(tmp_dir, ignore_errors=True)


    # --- 11. Content Distillation & Token Optimization Tests ---
    def test_distill_search_snippet(self):
        raw = "   Example Business - Official Site. We provide web development in Bristol. Call 0117 123 4567.   "
        distilled = distill_search_snippet(raw, max_chars=100)
        self.assertIn("Example Business", distilled)
        self.assertIn("0117 123 4567", distilled)
        self.assertLessEqual(len(distilled), 103)

    def test_distill_extracted_page(self):
        raw_page = """
        Home | About | Contact | Services
        Cookie Policy: Accept all cookies. We use cookies to enhance your experience.
        
        Welcome to Envisage Planning Ltd.
        We are town planners based in Plymouth, Devon.
        Our director Stacie Henderson leads our planning team.
        
        Contact Us:
        Registered Office: Studio 4, Plymouth Science Park, PL6 8BX
        Email: stacie@envisage-planning.co.uk
        Phone: 01752 987654
        Company Number: 11223344
        
        All rights reserved. Built with WordPress.
        """
        distilled = distill_extracted_page(raw_page, max_chars=1000)
        # Verify vital facts are preserved
        self.assertIn("Envisage Planning Ltd", distilled)
        self.assertIn("Stacie Henderson", distilled)
        self.assertIn("PL6 8BX", distilled)
        self.assertIn("stacie@envisage-planning.co.uk", distilled)
        self.assertIn("01752 987654", distilled)
        self.assertIn("11223344", distilled)
        # Verify noise was stripped
        self.assertNotIn("Cookie Policy", distilled)
        self.assertNotIn("Built with WordPress", distilled)
        self.assertNotIn("Accept all cookies", distilled)

    def test_companies_house_token_location_matching(self):
        addr = "14 Tweseldown Road, Church Crookham, Hampshire, GU52 8DE"
        self.assertTrue(_matches_location(addr, "Fleet GU52"))
        self.assertFalse(_matches_location("24a Popes Lane, London, W5 4NB", "Fleet GU52"))

    def test_compact_lead_payload(self):
        from main import build_compact_lead_payload
        raw_lead = self.by_id.get(57795834)
        if raw_lead:
            lead = normalize_single_lead(raw_lead)
            compact = build_compact_lead_payload(lead)
            data = json.loads(compact)
            self.assertEqual(data["project_id"], 57795834)
            self.assertIn("email_mask", data)
            self.assertNotIn("full_description", data)
            self.assertLess(len(compact), len(lead.model_dump_json(indent=2)))

    def test_url_dedup_normalization(self):
        self.assertEqual(
            _normalize_dedup_url("https://uk.linkedin.com/in/kim-sutton-a2b26a277"),
            _normalize_dedup_url("https://linkedin.com/in/kim-sutton-a2b26a277"),
        )

    def test_discovery_budget_and_tool_dedup_callbacks(self):
        from types import SimpleNamespace
        from google.adk.models.llm_request import LlmRequest
        from agents.discovery import _dedup_and_cap_before_tool, _enforce_discovery_budget_before_model

        state = {}
        ctx = SimpleNamespace(state=state)
        search_tool = SimpleNamespace(name="tavily_web_search")
        crawl_tool = SimpleNamespace(name="crawl_contact_pages")
        extract_tool = SimpleNamespace(name="tavily_extract_pages")

        # 1. First search passes; duplicate query is skipped
        self.assertIsNone(_dedup_and_cap_before_tool(search_tool, {"query": "  EnthusiastMotorsNI  "}, ctx))
        dup = _dedup_and_cap_before_tool(search_tool, {"query": "enthusiastmotorsni"}, ctx)
        self.assertIsNotNone(dup)
        self.assertIn("skipped", dup)

        # 2. First domain crawl passes; redundant extract on same domain's /contact is skipped
        self.assertIsNone(_dedup_and_cap_before_tool(crawl_tool, {"domain_or_website": "https://www.enthusiastmotorsni.com"}, ctx))
        dup_ext = _dedup_and_cap_before_tool(extract_tool, {"urls": ["https://enthusiastmotorsni.com/contact"]}, ctx)
        self.assertIsNotNone(dup_ext)
        self.assertIn("skipped", dup_ext)

        # 3. Turn 1 & 2 allow tools; Turn 3 disables function calling via mode='NONE'
        req1 = LlmRequest()
        _enforce_discovery_budget_before_model(ctx, req1)
        self.assertTrue(req1.config is None or req1.config.tool_config is None)

        req2 = LlmRequest()
        _enforce_discovery_budget_before_model(ctx, req2)
        self.assertTrue(req2.config is None or req2.config.tool_config is None)

        req3 = LlmRequest()
        _enforce_discovery_budget_before_model(ctx, req3)
        self.assertIsNotNone(req3.config)
        self.assertEqual(str(req3.config.tool_config.function_calling_config.mode).split(".")[-1], "NONE")
        self.assertEqual(len(req3.contents), 1)


if __name__ == "__main__":
    unittest.main()
