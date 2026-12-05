"""Changing a person's draft source must not route roommates or mix source sets."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from admin_groups_store import PreviewStore


class PersonDraftIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.path = self.base / "draft.json"
        self.catalog_path = self.base / "catalog.json"
        self.store = PreviewStore(self.path, self.catalog_path)

    @staticmethod
    def groups(prefix, account="account1"):
        return {purpose: {"id": prefix + "-" + purpose,
                          "title": prefix + " " + purpose,
                          "account_id": account}
                for purpose in ("attendance", "activity", "idle")}

    def test_move_one_person_leaves_other_person_exactly_unchanged(self):
        # A and B may share one program room. A room is not a source-routing key.
        self.store.assign_person("A", "ONLINE", self.groups("online"))
        self.store.assign_person("B", "ONLINE", self.groups("online"), policy="verified_checkin")
        person_b_before = json.dumps(self.store.get_person("B"), ensure_ascii=False)
        self.store.assign_person("A", "ONLINE ชั่วคราว", self.groups("temporary"))
        self.assertEqual(json.dumps(self.store.get_person("B"), ensure_ascii=False), person_b_before)
        self.assertEqual(self.store.get_person("A")["department"], "ONLINE ชั่วคราว")
        reloaded = PreviewStore(self.path, self.catalog_path)
        self.assertEqual(json.dumps(reloaded.get_person("B"), ensure_ascii=False), person_b_before)
        self.assertNotIn("room", self.path.read_text("utf-8"))

    def test_new_person_group_set_replaces_old_set_without_fallback(self):
        self.store.assign_person("A", "ONLINE", self.groups("online"))
        new_groups = {"attendance": self.groups("temporary")["attendance"],
                      "activity": None, "idle": None}
        # Omitting old purposes must clear them, not inherit the previous source.
        self.store.assign_person("A", "ONLINE ชั่วคราว", {"attendance": new_groups["attendance"]})
        person = self.store.get_person("A")
        self.assertEqual(person["groups"], new_groups)
        self.assertNotIn("online-", json.dumps(person))
        self.assertEqual(PreviewStore(self.path, self.catalog_path).get_person("A")["groups"], new_groups)

    def test_group_metadata_secret_and_runtime_fields_are_not_persisted(self):
        groups = self.groups("sample")
        groups["attendance"].update({"session": "sensitive-example", "api_hash": "sensitive-example",
                                      "deadline": 1234, "checked_rounds": [1, 2, 3], "department": "OFFICE"})
        self.store.assign_person("A", "ONLINE", groups)
        assignment = self.store.get_person("A")
        self.assertEqual(set(assignment["groups"]["attendance"]), {"id", "title", "account_id"})
        content = self.path.read_text("utf-8")
        for forbidden in ("sensitive-example", "api_hash", "checked_rounds", "deadline"):
            self.assertNotIn(forbidden, content)

    def test_unknown_group_purpose_is_rejected_and_existing_draft_preserved(self):
        self.store.assign_person("A", "ONLINE", self.groups("online"))
        before_data = copy.deepcopy(self.store.data)
        before_bytes = self.path.read_bytes()
        groups = self.groups("temporary")
        groups["calendar"] = self.groups("temporary")["attendance"]
        with self.assertRaises(ValueError):
            self.store.assign_person("A", "ONLINE ชั่วคราว", groups)
        self.assertEqual(self.store.data, before_data)
        self.assertEqual(self.path.read_bytes(), before_bytes)

    def test_atomic_failure_preserves_existing_person_in_memory_and_on_disk(self):
        self.store.assign_person("A", "ONLINE", self.groups("online"))
        before_data = copy.deepcopy(self.store.data)
        before_bytes = self.path.read_bytes()
        with patch("admin_groups_store.os.replace", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.store.assign_person("A", "OFFICE", self.groups("office"))
        self.assertEqual(self.store.data, before_data)
        self.assertEqual(self.path.read_bytes(), before_bytes)
        self.assertEqual(list(self.base.glob(".admin-draft-*.tmp")), [])

    def test_old_draft_missing_person_groups_does_not_inherit_global_groups(self):
        old = PreviewStore._empty()
        old["groups"] = [{"id": "legacy-group", "title": "Old department-wide draft",
                           "account_id": "account1", "department": "ONLINE", "purpose": "attendance"}]
        old["assignments"] = [{"name": "A", "department": "ONLINE", "policy": "manual"}]
        self.path.write_text(json.dumps(old), "utf-8")
        before_bytes = self.path.read_bytes()
        loaded = PreviewStore(self.path, self.catalog_path)
        person = loaded.get_person("A")
        self.assertEqual(person["department"], "ONLINE")
        self.assertFalse(any((person.get("groups") or {}).values()))
        self.assertEqual(self.path.read_bytes(), before_bytes)

    def test_same_chat_cannot_cross_person_departments_even_with_another_account(self):
        self.store.assign_person("A", "ONLINE", self.groups("same-chat"))
        before_data = copy.deepcopy(self.store.data)
        before_bytes = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.store.assign_person("B", "OFFICE", self.groups("same-chat", account="account2"))
        self.assertEqual(self.store.data, before_data)
        self.assertEqual(self.path.read_bytes(), before_bytes)

    def test_two_people_in_same_department_may_use_same_groups(self):
        self.store.assign_person("A", "ONLINE", self.groups("same-chat"))
        self.store.assign_person("B", "ONLINE", self.groups("same-chat"))
        reloaded = PreviewStore(self.path, self.catalog_path)
        self.assertEqual(reloaded.get_person("A")["groups"], reloaded.get_person("B")["groups"])
        self.assertEqual(len(reloaded.data["assignments"]), 2)

    def test_legacy_global_draft_does_not_override_new_person_specific_choice(self):
        self.store.data["groups"] = [{"id": "claimed-chat", "title": "Original department",
                                      "account_id": "account1", "department": "ONLINE", "purpose": "activity"}]
        self.store.save()
        legacy_before = json.dumps(self.store.data["groups"], ensure_ascii=False)
        other = {"attendance": {"id": "claimed-chat", "title": "Same chat via another account", "account_id": "account2"},
                 "activity": None, "idle": None}
        self.store.assign_person("A", "OFFICE", other)
        self.assertEqual(self.store.get_person("A")["department"], "OFFICE")
        self.assertEqual(self.store.get_person("A")["groups"], other)
        self.assertEqual(json.dumps(self.store.data["groups"], ensure_ascii=False), legacy_before)

    def test_get_and_input_values_do_not_mutate_saved_person_by_alias(self):
        groups = self.groups("sample")
        self.store.assign_person("A", "ONLINE", groups)
        expected = copy.deepcopy(self.store.get_person("A"))
        groups["attendance"]["id"] = "unrelated-chat"
        exposed = self.store.get_person("A")
        exposed["department"] = "OFFICE"
        exposed["groups"]["activity"] = None
        self.assertEqual(self.store.get_person("A"), expected)


if __name__ == "__main__":
    unittest.main()
