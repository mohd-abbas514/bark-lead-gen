import unittest
from unittest.mock import MagicMock, patch

from siren_listener.lead_siren import get_resource_path, load_config
from tools.google_sheets_tool import get_clean_matched_business, sync_lead_to_google_sheet


class TestGoogleSheetsFilterAndSiren(unittest.TestCase):
    def test_get_clean_matched_business_rejects_null_variants(self):
        for bad_val in (None, "", "   ", "None", "none", "null", "NULL", "N/A", "n/a"):
            self.assertEqual(
                get_clean_matched_business({"matched_business_name": bad_val}),
                "",
                f"Expected {bad_val!r} to be treated as missing",
            )

    def test_get_clean_matched_business_accepts_valid_name(self):
        self.assertEqual(
            get_clean_matched_business({"matched_business_name": "  Acme Plumbing Ltd  "}),
            "Acme Plumbing Ltd",
        )

    @patch("tools.google_sheets_tool.requests.post")
    @patch("tools.google_sheets_tool.get_webhook_url", return_value="https://example.com/exec")
    def test_sync_skips_when_matched_business_is_null(self, _mock_url, mock_post):
        for bad_val in (None, "", "None", "null"):
            result = sync_lead_to_google_sheet({"project_id": 1, "matched_business_name": bad_val})
            self.assertFalse(result)
        mock_post.assert_not_called()

    @patch("tools.google_sheets_tool.broadcast_lead_siren")
    @patch("tools.google_sheets_tool.requests.post")
    @patch("tools.google_sheets_tool.get_webhook_url", return_value="https://example.com/exec")
    def test_sync_posts_when_matched_business_present(self, _mock_url, mock_post, mock_broadcast):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "success", "siren_sent": True}
        mock_post.return_value = resp

        result = sync_lead_to_google_sheet(
            {
                "project_id": 123,
                "buyer_name": "John",
                "matched_business_name": "Acme Ltd",
                "city": "London",
            }
        )
        self.assertTrue(result)
        mock_post.assert_called_once()
        sent_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["matched_business_name"], "Acme Ltd")
        mock_broadcast.assert_not_called()

    @patch("tools.google_sheets_tool.broadcast_lead_siren", return_value=True)
    @patch("tools.google_sheets_tool.requests.post")
    @patch("tools.google_sheets_tool.get_webhook_url", return_value="https://example.com/exec")
    def test_sync_falls_back_to_python_siren_when_script_did_not_send(self, _mock_url, mock_post, mock_broadcast):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "success", "siren_sent": False}
        mock_post.return_value = resp

        result = sync_lead_to_google_sheet(
            {
                "project_id": 456,
                "buyer_name": "Jane",
                "matched_business_name": "Beta Services Ltd",
                "city": "Manchester",
                "lead_category": "Web Design",
            }
        )
        self.assertTrue(result)
        mock_broadcast.assert_called_once_with(
            matched_business="Beta Services Ltd",
            city="Manchester",
            lead_category="Web Design",
        )

    @patch("tools.google_sheets_tool.broadcast_lead_siren")
    @patch("tools.google_sheets_tool.requests.post")
    @patch("tools.google_sheets_tool.get_webhook_url", return_value="https://example.com/exec")
    def test_sync_returns_false_when_script_skips(self, _mock_url, mock_post, mock_broadcast):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "skipped", "reason": "missing_matched_business"}
        mock_post.return_value = resp

        result = sync_lead_to_google_sheet({"project_id": 789, "matched_business_name": "Acme Ltd"})
        self.assertFalse(result)
        mock_broadcast.assert_not_called()

    def test_siren_config_and_wav_present(self):
        cfg = load_config()
        self.assertTrue(cfg["ntfy_topic"])
        self.assertTrue(get_resource_path("siren.wav").exists())


if __name__ == "__main__":
    unittest.main()
