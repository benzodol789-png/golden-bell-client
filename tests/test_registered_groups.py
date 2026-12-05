"""Two-stage group registration must never silently reroute an employee."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from admin_groups_store import PreviewStore
from admin_group_registry import accept_catalog


class RegisteredGroupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.path = self.base / "draft.json"
        self.catalog_path = self.base / "catalog.json"
        self.store = PreviewStore(self.path, self.catalog_path)
        self.attendance = self.group("-100101", "Attendance")
        self.activity = self.group("-100102", "Activities")
        self.idle = self.group("-100103", "Idle warnings")
        self.temporary = self.group("-100201", "Temporary attendance")
        self.store.catalog = [copy.deepcopy(g) for g in (self.attendance, self.activity, self.idle, self.temporary)]
        self.store.accounts = [{"id": "trial_admin", "label": "Admin", "status": "connected"}]
        self.store.catalog_is_live = True
        self.store.catalog_is_demo = False

    @staticmethod
    def group(gid, title, account="trial_admin"):
        return {"id": gid, "title": title, "account_id": account}

    def register_original(self):
        for purpose, group in (("attendance", self.attendance), ("activity", self.activity), ("idle", self.idle)):
            self.store.register_group(group, "ONLINE", purpose)

    def assert_unchanged_on_rejection(self, operation):
        before_data = copy.deepcopy(self.store.data)
        before_bytes = self.path.read_bytes() if self.path.exists() else None
        with self.assertRaises(ValueError):
            operation()
        self.assertEqual(self.store.data, before_data)
        self.assertEqual(self.path.read_bytes() if self.path.exists() else None, before_bytes)

    def test_registering_group_alone_creates_no_person_assignment(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.assertEqual(self.store.data["assignments"], [])
        registered = self.store.registered_groups("ONLINE", "attendance")
        self.assertEqual(len(registered), 1)
        self.assertEqual(registered[0]["id"], self.attendance["id"])
        self.assertEqual(registered[0]["department"], "ONLINE")
        self.assertEqual(registered[0]["purpose"], "attendance")

    def test_successful_telegram_read_only_populates_catalog_not_program_registry(self):
        self.store.assign_person("A", "ONLINE", {"attendance": self.attendance})
        before_data = copy.deepcopy(self.store.data)
        before_bytes = self.path.read_bytes()
        payload = {"source": "live", "captured_at": "2026-12-06T00:00:00+00:00",
                   "accounts": [{"id": "trial_admin", "label": "Admin"}],
                   "groups": [self.activity, self.temporary]}
        self.assertTrue(accept_catalog(self.store, payload))
        self.assertEqual(len(self.store.catalog), 2)
        self.assertTrue(self.store.catalog_is_live)
        self.assertEqual(self.store.data, before_data)
        self.assertEqual(self.path.read_bytes(), before_bytes)
        self.assertEqual(self.store.registered_groups(), [])

    def test_nonlive_catalog_cannot_replace_successful_read(self):
        before_catalog = copy.deepcopy(self.store.catalog)
        before_data = copy.deepcopy(self.store.data)
        for source in (None, "cached", "demo"):
            payload = {"source": source, "accounts": [{"id": "trial_admin", "label": "Admin"}],
                       "groups": [self.temporary]}
            with self.subTest(source=source):
                self.assertFalse(accept_catalog(self.store, payload))
                self.assertEqual(self.store.catalog, before_catalog)
                self.assertEqual(self.store.data, before_data)
                self.assertFalse(self.path.exists())

    def test_register_and_remove_leave_all_existing_assignments_exactly_unchanged(self):
        self.store.assign_person("A", "ONLINE", {"attendance": self.attendance}, policy="verified_checkin")
        self.store.assign_person("B", "ONLINE", {"activity": self.activity})
        before = json.dumps(self.store.data["assignments"], ensure_ascii=False)
        self.store.register_group(self.temporary, "ONLINE ชั่วคราว", "attendance")
        self.assertEqual(json.dumps(self.store.data["assignments"], ensure_ascii=False), before)
        self.store.remove_registered_group(self.temporary["id"], "ONLINE ชั่วคราว", "attendance")
        self.assertEqual(json.dumps(self.store.data["assignments"], ensure_ascii=False), before)

    def test_cached_or_demo_catalog_cannot_register_a_group(self):
        for live in (False, None):
            with self.subTest(live=live):
                self.store.catalog_is_live = live
                self.assert_unchanged_on_rejection(lambda: self.store.register_group(self.attendance, "ONLINE", "attendance"))

    def test_registration_requires_exact_live_id_account_and_title(self):
        for field, value in (("id", "-100999"), ("account_id", "other_account"), ("title", "Different title")):
            changed = dict(self.attendance, **{field: value})
            with self.subTest(field=field):
                self.assert_unchanged_on_rejection(lambda g=changed: self.store.register_group(g, "ONLINE", "attendance"))

    def test_group_id_cannot_be_registered_across_departments_via_another_account(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        other_account = dict(self.attendance, account_id="another_admin")
        self.store.catalog.append(other_account)
        self.assert_unchanged_on_rejection(lambda: self.store.register_group(other_account, "OFFICE", "activity"))

    def test_registry_filters_department_and_purpose_independently(self):
        self.register_original()
        self.store.register_group(self.temporary, "ONLINE ชั่วคราว", "attendance")
        self.assertEqual(len(self.store.registered_groups()), 4)
        self.assertEqual(len(self.store.registered_groups(department="ONLINE")), 3)
        self.assertEqual(len(self.store.registered_groups(purpose="attendance")), 2)
        self.assertEqual(self.store.registered_groups("OFFICE", "attendance"), [])
        exposed = self.store.registered_groups()
        exposed[0]["title"] = "tampered"
        self.assertNotEqual(self.store.registered_groups()[0]["title"], "tampered")

    def test_registered_person_choice_works_after_reload_without_live_catalog(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        reloaded = PreviewStore(self.path, self.catalog_path)
        self.assertFalse(getattr(reloaded, "catalog_is_live", False))
        reloaded.assign_registered_person("A", "ONLINE", {"attendance": self.attendance})
        self.assertEqual(reloaded.get_person("A")["groups"], {
            "attendance": self.attendance, "activity": None, "idle": None,
        })

    def test_88ok_activity_only_survives_reload_without_borrowing_attendance(self):
        self.store.register_group(self.attendance, "ONLINE ชั่วคราว", "attendance")
        self.store.register_group(self.activity, "ONLINE ชั่วคราว", "activity")
        self.store.assign_registered_person("A", "ONLINE ชั่วคราว", {
            "attendance": self.attendance, "activity": self.activity,
        })
        original_person = self.store.get_person("A")
        office_activity = self.group("-100301", "Separate activities")
        self.store.catalog.append(office_activity)
        self.store.register_group(office_activity, "88OK", "activity")

        reloaded = PreviewStore(self.path, self.catalog_path)
        self.assertEqual(reloaded.get_person("A"), original_person)
        self.assertIsNone(reloaded.get_person("B"))
        self.assertEqual(reloaded.registered_groups("88OK", "attendance"), [])
        self.assertEqual(len(reloaded.registered_groups("88OK", "activity")), 1)
        reloaded.assign_registered_person("B", "88OK", {"activity": office_activity})
        again = PreviewStore(self.path, self.catalog_path)
        self.assertEqual(again.get_person("B")["groups"], {
            "attendance": None, "activity": office_activity, "idle": None,
        })
        self.assertEqual(again.get_person("A"), original_person)

    def test_88ok_cannot_register_or_select_another_departments_group(self):
        self.store.register_group(self.activity, "ONLINE ชั่วคราว", "activity")
        self.assert_unchanged_on_rejection(
            lambda: self.store.register_group(self.activity, "88OK", "activity"))
        self.assert_unchanged_on_rejection(
            lambda: self.store.assign_registered_person("B", "88OK", {"activity": self.activity}))

    def test_person_selection_rejects_unregistered_wrong_purpose_department_or_account(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        cases = [
            ("ONLINE", {"activity": self.activity}),
            ("ONLINE", {"activity": self.attendance}),
            ("OFFICE", {"attendance": self.attendance}),
            ("ONLINE", {"attendance": dict(self.attendance, account_id="other_account")}),
        ]
        for department, groups in cases:
            with self.subTest(department=department, groups=groups):
                self.assert_unchanged_on_rejection(lambda d=department, g=groups: self.store.assign_registered_person("A", d, g))

    def test_strict_person_save_replaces_whole_group_set_and_preserves_other_person(self):
        self.register_original()
        original = {"attendance": self.attendance, "activity": self.activity, "idle": self.idle}
        self.store.assign_registered_person("A", "ONLINE", original)
        self.store.assign_registered_person("B", "ONLINE", original, policy="verified_checkin")
        b_before = json.dumps(self.store.get_person("B"), ensure_ascii=False)
        self.store.register_group(self.temporary, "ONLINE ชั่วคราว", "attendance")
        self.store.assign_registered_person("A", "ONLINE ชั่วคราว", {"attendance": self.temporary})
        self.assertEqual(self.store.get_person("A")["groups"], {
            "attendance": self.temporary, "activity": None, "idle": None,
        })
        self.assertEqual(json.dumps(self.store.get_person("B"), ensure_ascii=False), b_before)

    def test_explicit_empty_groups_are_allowed_and_clear_previous_selection(self):
        self.register_original()
        self.store.assign_registered_person("A", "ONLINE", {"attendance": self.attendance, "activity": self.activity})
        self.store.assign_registered_person("A", "ONLINE", {"attendance": None, "activity": None, "idle": None})
        self.assertEqual(self.store.get_person("A")["groups"], {"attendance": None, "activity": None, "idle": None})

    def test_in_use_registration_cannot_be_removed(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.assign_registered_person("A", "ONLINE", {"attendance": self.attendance})
        self.assert_unchanged_on_rejection(lambda: self.store.remove_registered_group(self.attendance["id"], "ONLINE", "attendance"))

    def test_registering_same_group_again_is_idempotent_and_cannot_switch_in_use_account(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.assertEqual(len(self.store.registered_groups()), 1)
        self.store.assign_registered_person("A", "ONLINE", {"attendance": self.attendance})
        other_account = dict(self.attendance, account_id="another_admin")
        self.store.catalog.append(other_account)
        self.assert_unchanged_on_rejection(lambda: self.store.register_group(other_account, "ONLINE", "attendance"))

    def test_person_label_comes_from_registered_group_not_caller_supplied_text(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        caller_value = dict(self.attendance, title="Unverified display name")
        self.store.assign_registered_person("A", "ONLINE", {"attendance": caller_value})
        self.assertEqual(self.store.get_person("A")["groups"]["attendance"], self.attendance)

    def test_same_chat_can_have_two_purposes_and_removal_checks_the_actual_purpose(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.register_group(self.attendance, "ONLINE", "activity")
        self.store.assign_registered_person("A", "ONLINE", {"attendance": self.attendance})
        before_person = self.store.get_person("A")
        self.store.remove_registered_group(self.attendance["id"], "ONLINE", "activity")
        self.assertEqual(len(self.store.registered_groups()), 1)
        self.assertEqual(self.store.get_person("A"), before_person)

    def test_atomic_failures_preserve_registry_assignments_and_disk(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.register_group(self.activity, "ONLINE", "activity")
        self.store.assign_registered_person("A", "ONLINE", {"attendance": self.attendance})
        operations = [
            lambda: self.store.register_group(self.idle, "ONLINE", "idle"),
            lambda: self.store.remove_registered_group(self.activity["id"], "ONLINE", "activity"),
            lambda: self.store.assign_registered_person("A", "ONLINE", {"activity": self.activity}),
        ]
        for index, operation in enumerate(operations):
            with self.subTest(operation=index):
                before_data = copy.deepcopy(self.store.data)
                before_bytes = self.path.read_bytes()
                with patch("admin_groups_store.os.replace", side_effect=PermissionError("denied")):
                    with self.assertRaises(PermissionError):
                        operation()
                self.assertEqual(self.store.data, before_data)
                self.assertEqual(self.path.read_bytes(), before_bytes)
                self.assertEqual(list(self.base.glob(".admin-draft-*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
