"""Offline tests for the market data provider permission matrix.

No broker contact, no external data downloads. All tests use the code-owned
permission records and explicit lookup callables.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.market_data.permissions import (
    PERMISSION_CHECK_DATE,
    BUILTIN_PERMISSION_IDS,
    collection_gate,
    import_authorization_record,
    permission_for,
    permission_lookup_from_records,
    provider_permission_records,
)


class PermissionRecordsTests(unittest.TestCase):
    def test_records_are_non_empty(self):
        records = provider_permission_records()
        self.assertGreater(len(records), 0)

    def test_every_record_has_required_keys(self):
        required = {
            "provider_id", "name", "status", "automated_collection",
            "scheduled_archival", "live_collection_allowed", "terms_url",
            "evidence_url", "checked_at", "notes", "next_action",
        }
        for record in provider_permission_records():
            self.assertTrue(required.issubset(record.keys()), record)

    def test_all_built_in_providers_blocked_by_default(self):
        for record in provider_permission_records():
            self.assertFalse(record["live_collection_allowed"])

    def test_checked_at_is_consistent(self):
        for record in provider_permission_records():
            expected = "2027-01-02" if record["provider_id"] == "tejhq" else PERMISSION_CHECK_DATE
            self.assertEqual(record["checked_at"], expected)

    def test_builtin_ids_match_records(self):
        ids = set(BUILTIN_PERMISSION_IDS)
        record_ids = {r["provider_id"] for r in provider_permission_records()}
        self.assertEqual(ids, record_ids)

    def test_kotak_historical_is_blocked(self):
        record = permission_for("kotak_historical")
        self.assertEqual(record["provider_id"], "kotak_historical")
        self.assertFalse(record["live_collection_allowed"])
        self.assertIn("written", record["next_action"].lower())

    def test_nse_is_permission_required(self):
        record = permission_for("nse_historical")
        self.assertEqual(record["status"], "permission_required")
        self.assertFalse(record["live_collection_allowed"])

    def test_unknown_provider_returns_default_unverified(self):
        record = permission_for("nonexistent_provider")
        self.assertEqual(record["provider_id"], "nonexistent_provider")
        self.assertFalse(record["live_collection_allowed"])
        self.assertEqual(record["status"], "unverified")


class CollectionGateTests(unittest.TestCase):
    def test_empty_request_is_not_eligible(self):
        result = collection_gate([])
        self.assertFalse(result["eligible"])
        self.assertEqual(result["requested_provider_ids"], [])

    def test_all_blocked_providers_return_blocked(self):
        result = collection_gate(["kotak_historical", "nse_historical"])
        self.assertFalse(result["eligible"])
        self.assertEqual(len(result["blocked_providers"]), 2)
        self.assertEqual(result["allowed_provider_ids"], [])

    def test_lookup_can_allow_providers(self):
        records = {
            "permitted_source": {
                "provider_id": "permitted_source",
                "name": "Permitted Source",
                "status": "permitted",
                "live_collection_allowed": True,
                "next_action": "Monitor.",
            },
        }
        lookup = permission_lookup_from_records(records.values())
        result = collection_gate(["permitted_source"], lookup=lookup)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["allowed_provider_ids"], ["permitted_source"])
        self.assertEqual(result["blocked_providers"], [])

    def test_mixed_allowed_and_blocked(self):
        records = {
            "permitted_source": {
                "provider_id": "permitted_source",
                "name": "Permitted Source",
                "status": "permitted",
                "live_collection_allowed": True,
                "next_action": "Monitor.",
            },
            "kotak_historical": {
                "provider_id": "kotak_historical",
                "name": "Kotak Neo Historical Data API",
                "status": "unverified_for_automation",
                "live_collection_allowed": False,
                "next_action": "Obtain written confirmation.",
            },
        }
        lookup = permission_lookup_from_records(records.values())
        result = collection_gate(["permitted_source", "kotak_historical"], lookup=lookup)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["allowed_provider_ids"], ["permitted_source"])
        self.assertEqual(len(result["blocked_providers"]), 1)
        self.assertEqual(result["blocked_providers"][0]["provider_id"], "kotak_historical")


class ImportAuthorizationRecordTests(unittest.TestCase):
    def test_record_has_all_fields(self):
        record = import_authorization_record(
            import_id="imp-001",
            imported_at="2026-12-30T09:00:00+00:00",
            source_label="operator-csv",
            authorization_note="Operator-authorized sample CSV.",
            format="csv",
            content_sha256="abc123",
            submitted_count=10,
            accepted_count=9,
            duplicate_count=0,
            rejected_count=1,
            summary={"note": "test"},
        )
        self.assertEqual(record["import_id"], "imp-001")
        self.assertEqual(record["source_label"], "operator-csv")
        self.assertEqual(record["authorization_note"], "Operator-authorized sample CSV.")
        self.assertEqual(record["format"], "csv")
        self.assertEqual(record["content_sha256"], "abc123")
        self.assertEqual(record["submitted_count"], 10)
        self.assertEqual(record["accepted_count"], 9)
        self.assertEqual(record["duplicate_count"], 0)
        self.assertEqual(record["rejected_count"], 1)
        self.assertEqual(record["summary"], {"note": "test"})

    def test_record_defaults(self):
        record = import_authorization_record(
            import_id="imp-002",
            imported_at="2026-12-30T09:00:00+00:00",
            source_label="operator-csv",
            authorization_note="Note.",
            format="csv",
            content_sha256="def456",
        )
        self.assertEqual(record["submitted_count"], 0)
        self.assertEqual(record["accepted_count"], 0)
        self.assertEqual(record["duplicate_count"], 0)
        self.assertEqual(record["rejected_count"], 0)
        self.assertEqual(record["summary"], {})


if __name__ == "__main__":
    unittest.main()
