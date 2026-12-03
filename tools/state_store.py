import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from config import settings
from schemas.lead_schema import JudgedLeadOutput


class LeadStateStore:
    """SQLite-backed registry for delta filtering, crash recovery, buyer deduplication, and JSON export."""

    def __init__(self, db_path: Path = settings.STATE_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_leads (
                    project_id INTEGER PRIMARY KEY,
                    buyer_user_id INTEGER,
                    status TEXT NOT NULL,
                    signal_tier TEXT,
                    matched_business_name TEXT,
                    confidence_score INTEGER,
                    result_json TEXT,
                    processed_at TEXT NOT NULL
                )
                """
            )
            # Create indices for fast lookup
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_buyer_user_id ON processed_leads(buyer_user_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_status ON processed_leads(status)"
            )

            # Dynamic column migration for new founder track fields
            cols_cur = conn.execute("PRAGMA table_info(processed_leads)")
            existing_cols = {row["name"] for row in cols_cur.fetchall()}
            new_columns = [
                ("discovery_track", "TEXT"),
                ("person_match_verified", "INTEGER DEFAULT 0"),
                ("best_outreach_channel", "TEXT"),
                ("best_outreach_target", "TEXT"),
            ]
            for col_name, col_def in new_columns:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE processed_leads ADD COLUMN {col_name} {col_def}")

            conn.commit()

    def get_processed_ids(self) -> Set[int]:
        """Return all project_ids already handled (enriched, skipped, or failed)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT project_id FROM processed_leads WHERE status IN ('enriched', 'skipped_low_signal', 'dedup_reused')"
            ).fetchall()
        return {int(row["project_id"]) for row in rows}

    def get_enriched_by_buyer_user_id(self, buyer_user_id: Optional[int]) -> Optional[Dict[str, Any]]:
        """Find previous enriched lead data for the same buyer to prevent duplicate discovery."""
        if not buyer_user_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT result_json FROM processed_leads
                WHERE buyer_user_id = ? AND status = 'enriched' AND result_json IS NOT NULL
                ORDER BY confidence_score DESC, processed_at DESC
                LIMIT 1
                """,
                (buyer_user_id,),
            ).fetchone()
            if row and row["result_json"]:
                try:
                    return json.loads(row["result_json"])
                except Exception:
                    return None
        return None

    def clear_low_signal_skips(self) -> int:
        """Remove previously recorded skips so improved triage can re-evaluate all leads."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM processed_leads WHERE status = 'skipped_low_signal'"
            )
            conn.commit()
            return cursor.rowcount

    def save_lead_result(
        self,
        project_id: int,
        status: str,
        signal_tier: str,
        buyer_user_id: Optional[int] = None,
        result_payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist a single lead result immediately after processing."""
        matched_name = None
        confidence = None
        discovery_track = None
        person_match_verified = 0
        best_outreach_channel = None
        best_outreach_target = None
        serialized = None

        if result_payload:
            matched_name = result_payload.get("matched_business_name")
            confidence = result_payload.get("confidence_score")
            discovery_track = result_payload.get("discovery_track")
            person_match_verified = 1 if result_payload.get("person_match_verified") else 0
            best_outreach_channel = result_payload.get("best_outreach_channel")
            best_outreach_target = result_payload.get("best_outreach_target")
            serialized = json.dumps(result_payload, ensure_ascii=False)

        now_iso = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO processed_leads (
                    project_id,
                    buyer_user_id,
                    status,
                    signal_tier,
                    matched_business_name,
                    confidence_score,
                    discovery_track,
                    person_match_verified,
                    best_outreach_channel,
                    best_outreach_target,
                    result_json,
                    processed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    buyer_user_id = excluded.buyer_user_id,
                    status = excluded.status,
                    signal_tier = excluded.signal_tier,
                    matched_business_name = excluded.matched_business_name,
                    confidence_score = excluded.confidence_score,
                    discovery_track = excluded.discovery_track,
                    person_match_verified = excluded.person_match_verified,
                    best_outreach_channel = excluded.best_outreach_channel,
                    best_outreach_target = excluded.best_outreach_target,
                    result_json = excluded.result_json,
                    processed_at = excluded.processed_at
                """,
                (
                    project_id,
                    buyer_user_id,
                    status,
                    signal_tier,
                    matched_name,
                    confidence,
                    discovery_track,
                    person_match_verified,
                    best_outreach_channel,
                    best_outreach_target,
                    serialized,
                    now_iso,
                ),
            )
            conn.commit()

    def export_enriched_json(self, output_path: Path = settings.OUTPUT_JSON_PATH) -> int:
        """
        Write all enriched lead JSON objects from SQLite to a clean JSON array file,
        strictly validating and normalizing every record against JudgedLeadOutput.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT result_json FROM processed_leads
                WHERE status IN ('enriched', 'dedup_reused') AND result_json IS NOT NULL
                ORDER BY confidence_score DESC, processed_at DESC
                """
            ).fetchall()

        validated_records: List[Dict[str, Any]] = []
        for row in rows:
            try:
                raw_data = json.loads(row["result_json"])
                model_obj = JudgedLeadOutput.model_validate(raw_data)
                validated_records.append(model_obj.model_dump())
            except Exception as e:
                # If migration/validation fails on legacy row, attempt recovery or log
                continue

        output_path.write_text(
            json.dumps(validated_records, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return len(validated_records)

    def get_summary_stats(self) -> Dict[str, int]:
        """Return counts grouped by processing status."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM processed_leads GROUP BY status"
            ).fetchall()
        return {row["status"]: int(row["cnt"]) for row in rows}
