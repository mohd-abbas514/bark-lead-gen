import unittest
from google.genai import types
from tools.token_tracker import PipelineTokenTracker, LeadTokenStats, AgentTokenStats


class TestTokenTracker(unittest.TestCase):
    def test_record_usage_with_genai_metadata(self):
        tracker = PipelineTokenTracker()

        metadata = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1500,
            candidates_token_count=250,
            cached_content_token_count=100,
            thoughts_token_count=50,
            total_token_count=1750,
        )

        p_cnt, c_cnt = tracker.record_usage(
            project_id=101,
            author="extractor_agent",
            usage_metadata=metadata,
        )

        self.assertEqual(p_cnt, 1500)
        self.assertEqual(c_cnt, 250)
        self.assertEqual(tracker.total_prompt_tokens, 1500)
        self.assertEqual(tracker.total_candidates_tokens, 250)
        self.assertEqual(tracker.total_cached_tokens, 100)
        self.assertEqual(tracker.total_thoughts_tokens, 50)
        self.assertEqual(tracker.total_tokens, 1750)
        self.assertEqual(tracker.total_llm_calls, 1)

        # Agent breakdown
        self.assertIn("extractor_agent", tracker.agent_stats)
        ag = tracker.agent_stats["extractor_agent"]
        self.assertEqual(ag.prompt_tokens, 1500)
        self.assertEqual(ag.candidates_tokens, 250)
        self.assertEqual(ag.total_tokens, 1750)
        self.assertEqual(ag.calls, 1)

        # Lead breakdown
        self.assertIn(101, tracker.lead_stats)
        ld = tracker.lead_stats[101]
        self.assertEqual(ld.prompt_tokens, 1500)
        self.assertEqual(ld.candidates_tokens, 250)
        self.assertEqual(ld.total_tokens, 1750)
        self.assertEqual(ld.calls, 1)

    def test_record_usage_with_dict(self):
        tracker = PipelineTokenTracker()
        usage_dict = {
            "prompt_tokens": 800,
            "completion_tokens": 120,
        }

        p, c = tracker.record_usage(
            project_id=202,
            author="judge_agent",
            usage_metadata=usage_dict,
        )

        self.assertEqual(p, 800)
        self.assertEqual(c, 120)
        self.assertEqual(tracker.total_prompt_tokens, 800)
        self.assertEqual(tracker.total_candidates_tokens, 120)
        self.assertEqual(tracker.total_tokens, 920)

    def test_multi_agent_multi_lead_pipeline_summary(self):
        tracker = PipelineTokenTracker()

        # Lead 1: extractor + judge
        meta_ext = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000,
            candidates_token_count=150,
        )
        meta_judge = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=2000,
            candidates_token_count=300,
        )
        tracker.record_usage(101, "extractor_agent", meta_ext)
        tracker.record_usage(101, "judge_agent", meta_judge)
        tracker.record_lead_finished(101, status="enriched")

        # Lead 2: dedup reused
        tracker.record_dedup(102)
        tracker.record_lead_finished(102, status="dedup_reused")

        # Lead 3: web search failed
        meta_web = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=3000,
            candidates_token_count=400,
        )
        tracker.record_usage(103, "web_search_agent", meta_web)
        tracker.record_lead_finished(103, status="failed")

        # Totals
        self.assertEqual(tracker.total_prompt_tokens, 6000)
        self.assertEqual(tracker.total_candidates_tokens, 850)
        self.assertEqual(tracker.total_tokens, 6850)
        self.assertEqual(tracker.total_llm_calls, 3)

        summary = tracker.format_pipeline_summary()
        self.assertIn("COMPLETE PIPELINE TOKEN USAGE SUMMARY", summary)
        self.assertIn("Total Input (Prompt) Tokens:            6,000", summary)
        self.assertIn("Total Output (Candidate) Tokens:          850", summary)
        self.assertIn("TOTAL TOKEN USAGE:                      6,850", summary)
        self.assertIn("extractor_agent", summary)
        self.assertIn("judge_agent", summary)
        self.assertIn("web_search_agent", summary)
        self.assertIn("Lead 101", summary)
        self.assertIn("Lead 102", summary)
        self.assertIn("Lead 103", summary)

    def test_lead_summary_formatting(self):
        tracker = PipelineTokenTracker()
        tracker.record_dedup(555)
        self.assertIn("reused profile from deduplication", tracker.get_lead_summary(555))

        meta = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1200,
            candidates_token_count=350,
        )
        tracker.record_usage(777, "judge_agent", meta)
        tracker.record_lead_finished(777, status="enriched")
        summary = tracker.get_lead_summary(777)
        self.assertIn("Lead 777 used 1,550 tokens", summary)
        self.assertIn("Prompt: 1,200", summary)
        self.assertIn("Output: 350", summary)

    def test_empty_pipeline_summary(self):
        tracker = PipelineTokenTracker()
        summary = tracker.format_pipeline_summary()
        self.assertIn("COMPLETE PIPELINE TOKEN USAGE SUMMARY", summary)
        self.assertIn("Total Input (Prompt) Tokens:                0", summary)
        self.assertIn("Total Output (Candidate) Tokens:            0", summary)
        self.assertIn("TOTAL TOKEN USAGE:                          0", summary)


if __name__ == "__main__":
    unittest.main()
