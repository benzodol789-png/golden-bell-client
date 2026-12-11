"""Admin-added departments and renamed Telegram groups stay local and ID-based."""
import copy
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from admin_groups_store import DEPARTMENTS, PreviewStore


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.path = base / "draft.json"
        self.store = PreviewStore(self.path, base / "catalog.json")
        self.attendance = {"id": "-100101", "title": "Attendance", "account_id": "admin"}
        self.activity = {"id": "-100102", "title": "Activities", "account_id": "admin"}
        self.store.catalog = [copy.deepcopy(self.attendance), copy.deepcopy(self.activity)]
        self.store.accounts = [{"id": "admin", "label": "Admin", "status": "connected"}]
        self.store.catalog_is_live = True


class DepartmentTests(StoreCase):
    def test_builtins_come_first_and_added_department_persists(self):
        self.assertEqual(self.store.departments(), list(DEPARTMENTS))
        self.assertEqual(self.store.add_department("  ทดสอบ   ระบบ "), "ทดสอบ ระบบ")
        reloaded = PreviewStore(self.path, Path(self.tmp.name) / "catalog.json")
        self.assertEqual(reloaded.departments(), list(DEPARTMENTS) + ["ทดสอบ ระบบ"])

    def test_added_department_can_own_groups_and_people(self):
        self.store.add_department("ทดสอบ")
        self.store.register_group(self.attendance, "ทดสอบ", "attendance")
        self.store.assign_registered_person("EMPLOYEE-A", "ทดสอบ", {"attendance": self.attendance})
        self.assertEqual(self.store.get_person("EMPLOYEE-A")["department"], "ทดสอบ")
        with self.assertRaises(ValueError):
            self.store.register_group(self.attendance, "ONLINE", "attendance")

    def test_duplicate_blank_long_and_invisible_names_are_rejected_without_writing(self):
        self.store.add_department("ทดสอบ")
        before = self.path.read_bytes()
        for name in ("ทดสอบ", "online", "", "   ", "x" * 41, "a​b\n"):
            with self.assertRaises(ValueError, msg=repr(name)):
                self.store.add_department(name)
        self.assertEqual(self.path.read_bytes(), before)

    def test_remove_only_unused_added_department(self):
        with self.assertRaises(ValueError):
            self.store.remove_department("ONLINE")
        self.store.add_department("ทดสอบ")
        self.store.register_group(self.attendance, "ทดสอบ", "attendance")
        with self.assertRaises(ValueError):
            self.store.remove_department("ทดสอบ")
        self.store.remove_registered_group(self.attendance["id"], "ทดสอบ", "attendance")
        self.assertTrue(self.store.remove_department("ทดสอบ"))
        self.assertFalse(self.store.remove_department("ทดสอบ"))
        self.assertEqual(self.store.departments(), list(DEPARTMENTS))

    def test_department_with_person_cannot_be_removed(self):
        self.store.add_department("ทดสอบ")
        self.store.assign_person("EMPLOYEE-A", "ทดสอบ", {})
        with self.assertRaises(ValueError):
            self.store.remove_department("ทดสอบ")

    def test_draft_from_previous_version_without_departments_still_loads(self):
        self.path.write_text(json.dumps({"schema": 1, "preview_only": True, "groups": [], "assignments": []}),
                             encoding="utf-8")
        self.assertEqual(PreviewStore(self.path).departments(), list(DEPARTMENTS))


class RenameTests(StoreCase):
    def test_fresh_read_renames_registered_and_person_groups_by_exact_id_and_account(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.register_group(self.activity, "ONLINE", "activity")
        self.store.assign_registered_person("EMPLOYEE-A", "ONLINE", {"attendance": self.attendance})
        self.store.catalog = [{"id": "-100101", "title": "Attendance (new)", "account_id": "admin"},
                              {"id": "-100102", "title": "Activities", "account_id": "other-account"}]
        self.assertEqual(self.store.sync_group_titles(), 2)
        titles = {g["id"]: g["title"] for g in self.store.registered_groups()}
        self.assertEqual(titles, {"-100101": "Attendance (new)", "-100102": "Activities"})
        self.assertEqual(self.store.get_person("EMPLOYEE-A")["groups"]["attendance"]["title"], "Attendance (new)")
        self.assertEqual(PreviewStore(self.path).registered_groups()[0]["title"], "Attendance (new)")

    def test_missing_groups_keep_title_and_unchanged_read_writes_nothing(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        before = self.path.read_bytes()
        self.store.catalog = []
        self.assertEqual(self.store.sync_group_titles(), 0)
        self.store.catalog = [copy.deepcopy(self.attendance)]
        self.assertEqual(self.store.sync_group_titles(), 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_cached_catalog_never_renames(self):
        self.store.register_group(self.attendance, "ONLINE", "attendance")
        self.store.catalog_is_live = False
        self.store.catalog = [{"id": "-100101", "title": "Old cache", "account_id": "admin"}]
        self.assertEqual(self.store.sync_group_titles(), 0)


class RegistryWindowTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk unavailable: {error}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = PreviewStore(Path(self.tmp.name) / "draft.json", Path(self.tmp.name) / "catalog.json")

    def test_add_department_button_updates_choice_and_refresh_renames_saved_group(self):
        from admin_group_registry import GroupRegistry
        window = GroupRegistry(self.root, self.store)
        with patch("admin_group_registry.simpledialog.askstring", return_value="ทดสอบ"):
            window._add_department()
        self.assertIn("ทดสอบ", window.department_combo.cget("values"))
        self.assertEqual(window.department.get(), "ทดสอบ")
        payload = {"source": "live", "captured_at": "2026-12-11T02:00:00+00:00",
                   "accounts": [{"id": "admin", "label": "Admin"}],
                   "groups": [{"id": "-100101", "title": "Before", "account_id": "admin"}]}
        window._on_catalog(payload)
        window.available_tree.selection_set(window.available_tree.get_children()[0])
        window._add()
        payload["groups"][0]["title"] = "After"
        with patch.object(window, "_connect", lambda: window._on_catalog(payload)):
            window._refresh()
        self.assertEqual(self.store.registered_groups()[0]["title"], "After")
        self.assertEqual(window.registered_tree.item(window.registered_tree.get_children()[0])["values"][0], "After")
        self.assertIn("อัปเดตชื่อกลุ่ม", window.feedback.get())
        with patch("admin_group_registry.messagebox.askyesno", return_value=True), \
             patch("admin_group_registry.messagebox.showerror") as error:
            window._remove_department()
        error.assert_called_once()  # Still owns a group, so it stays.
        self.assertIn("ทดสอบ", self.store.departments())
        window.destroy()


if __name__ == "__main__":
    unittest.main()
