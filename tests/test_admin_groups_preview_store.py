"""Protect local drafts from affecting existing profiles or mixing departments."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from admin_groups_store import PreviewStore


class PreviewStoreIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.path = self.base / "draft.json"
        self.catalog_path = self.base / "catalog.json"
        self.store = PreviewStore(self.path, self.catalog_path)

    def group(self, department="ONLINE", account="account1", purpose="attendance"):
        return {"id": "-100123", "title": "Example group", "department": department,
                "account_id": account, "purpose": purpose}

    def test_a_chat_cannot_cross_departments_by_using_another_account(self):
        self.store.data["groups"] = [self.group(), self.group("OFFICE", "account2", "activity")]
        with self.assertRaises(ValueError):
            self.store.save()
        self.assertFalse(self.path.exists())

    def test_employee_uses_one_whole_department_without_per_field_sources(self):
        self.store.data["assignments"] = [{
            "name": "ABC", "department": "ONLINE ชั่วคราว", "policy": "manual",
            "activity_source": "ONLINE", "attendance_source": "OFFICE",
            "current_status": "checked", "deadline": 12345,
        }]
        self.store.save()
        reloaded = PreviewStore(self.path, self.catalog_path)
        self.assertEqual(reloaded.data["assignments"], [{
            "name": "ABC", "department": "ONLINE ชั่วคราว", "policy": "manual",
        }])

    def test_same_person_cannot_have_two_departments_in_draft(self):
        self.store.data["assignments"] = [
            {"name": "ABC", "department": "ONLINE", "policy": "manual"},
            {"name": "abc", "department": "OFFICE", "policy": "verified_checkin"},
        ]
        with self.assertRaises(ValueError):
            self.store.save()
        self.assertFalse(self.path.exists())

    def test_credentials_and_runtime_keys_are_never_saved(self):
        self.store.data.update({"session": "example-private-session", "api_hash": "example-private-hash",
                                "source_routes": {"ABC": "OFFICE"}, "runtime": {"enabled": True},
                                "account": {"label": "x", "status": "connected", "password": "example-password"}})
        group = self.group()
        group["credentials_path"] = "private-path"
        self.store.data["groups"] = [group]
        self.store.save()
        content = self.path.read_text("utf-8")
        for marker in ("example-private", "example-password", "private-path", "source_routes", "runtime", "connected"):
            self.assertNotIn(marker, content)
        persisted = json.loads(content)
        self.assertTrue(persisted["preview_only"])
        self.assertEqual(persisted["account"]["status"], "preview")

    def test_failed_atomic_replace_preserves_existing_draft(self):
        self.store.save()
        before = self.path.read_bytes()
        self.store.data["groups"] = [self.group()]
        with patch("admin_groups_store.os.replace", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.store.save()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.base.glob(".admin-draft-*.tmp")), [])

    def test_nonpreview_runtime_file_is_rejected_without_modification(self):
        self.path.write_text(json.dumps({"schema": 1, "preview_only": False, "groups": [self.group()]}), "utf-8")
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            PreviewStore(self.path, self.catalog_path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_default_storage_is_separate_from_existing_production_and_timer_files(self):
        existing = {}
        for relative in ("GoldenBell/prefs.json", "GoldenBellCheckin/user.txt",
                         "GoldenBellLocalTrial/prefs.json", "GoldenBellLocalTrial/employee-timers.json"):
            target = self.base / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"existing-profile-data")
            existing[target] = target.read_bytes()
        with patch.dict(os.environ, {"APPDATA": str(self.base)}):
            draft = PreviewStore()
            draft.save()
            self.assertEqual(draft.path, self.base / "GoldenBell/admin-groups-draft.json")
        for target, before in existing.items():
            self.assertEqual(target.read_bytes(), before)

    def test_catalog_does_not_claim_live_connection_and_filters_unknown_account(self):
        self.catalog_path.write_text(json.dumps({
            "accounts": [{"id": "account1", "label": "Local account", "status": "connected", "session": "private"}],
            "groups": [dict(self.group(), account_label="Local account"), self.group(account="missing-account")],
            "captured_at": "2026-12-05",
        }), "utf-8")
        loaded = PreviewStore(self.path, self.catalog_path)
        self.assertFalse(loaded.catalog_is_demo)
        self.assertEqual(len(loaded.catalog), 1)
        self.assertEqual(loaded.accounts, [{"id": "account1", "label": "Local account", "status": "cached"}])
        self.assertFalse(self.path.exists())

    def test_malformed_metadata_stays_empty_without_demo_or_overwriting_it(self):
        for bad_catalog in ([], {"accounts": [None], "groups": []},
                            {"accounts": [{"id": "account1", "label": "Local"}], "groups": ["bad-row"]}):
            with self.subTest(catalog=bad_catalog):
                self.catalog_path.write_text(json.dumps(bad_catalog), "utf-8")
                before = self.catalog_path.read_bytes()
                loaded = PreviewStore(self.path, self.catalog_path)
                self.assertTrue(loaded.catalog_is_demo)
                self.assertEqual(loaded.accounts, [])
                self.assertEqual(loaded.catalog, [])
                self.assertEqual(self.catalog_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
