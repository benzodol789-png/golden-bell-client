"""Production release reuses its installed profile without adopting trial data."""
import ast
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_module(filename):
    spec = importlib.util.spec_from_file_location("isolated_" + filename, ROOT / (filename + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseProfileTests(unittest.TestCase):
    def test_release_version_and_repositories_are_production(self):
        updater = load_module("updater")
        self.assertEqual(updater.APP_VERSION, "3.6.22")
        self.assertEqual(updater.GITHUB_REPO, "benzodol789-png/golden-bell-client")
        self.assertEqual(updater.API_LATEST, "https://api.github.com/repos/benzodol789-png/golden-bell-client/releases/latest")
        for name in ("student.py", "admin.py", "prefs.py", "theme.py"):
            self.assertNotIn("GoldenBellLocalTrial", (ROOT / name).read_text(encoding="utf-8"))

    def test_stale_admin_preferences_cannot_erase_employee_timer_state(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            admin = load_module("prefs")
            employee = load_module("prefs")
            self.assertEqual(admin.get("admin_name", ""), "")
            self.assertEqual(employee.get("volume", 80), 80)
            timer = {"name": "EMPLOYEE", "activity": {"deadline": 1234}, "attendance": {"reminder_shown": True}}
            employee.set("pilot_timers", timer)
            path = Path(temporary) / "GoldenBell" / "employee-timers.json"
            before = path.read_bytes()
            admin.set("admin_name", "Admin")
            admin.set("last_room", "Admin room")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(employee.get("pilot_timers", {}), timer)
            self.assertEqual(load_module("prefs").get("pilot_timers", {}), timer)
            shared = json.loads((path.parent / "prefs.json").read_text(encoding="utf-8"))
            self.assertNotIn("pilot_timers", shared)
            employee.set("volume", 45)
            self.assertEqual(path.read_bytes(), before)

    def test_upgrade_preserves_existing_room_volume_and_autostart_without_trial_data(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            production = Path(temporary) / "GoldenBell"
            production.mkdir()
            old = production / "prefs.json"
            old.write_text(json.dumps({"last_room": "Production room", "volume": 11, "autostart": False}), encoding="utf-8")
            trial = Path(temporary) / "GoldenBellLocalTrial"
            trial.mkdir()
            trial_file = trial / "prefs.json"
            trial_file.write_text(json.dumps({"last_room": "Trial room", "volume": 99}), encoding="utf-8")
            trial_bytes = trial_file.read_bytes()
            prefs = load_module("prefs")
            self.assertEqual(prefs.get("last_room", ""), "Production room")
            self.assertEqual(prefs.get("volume", 80), 11)
            self.assertFalse(prefs.get("autostart", True))
            prefs.set("volume", 50)
            self.assertEqual(trial_file.read_bytes(), trial_bytes)
            self.assertEqual(load_module("prefs").get("volume", 80), 50)
            self.assertEqual(load_module("prefs").get("last_room", ""), "Production room")

    def test_theme_preserves_production_selection_without_mutating_trial(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            production = Path(temporary) / "GoldenBell"
            production.mkdir()
            (production / "theme.txt").write_text("light", encoding="utf-8")
            trial = Path(temporary) / "GoldenBellLocalTrial"
            trial.mkdir()
            (trial / "theme.txt").write_text("dark", encoding="utf-8")
            theme = load_module("theme")
            self.assertEqual(theme.load_saved(), "light")
            self.assertEqual(Path(theme._pref_file()).parent.name, "GoldenBell")
            theme.save("dark")
            self.assertEqual(theme.load_saved(), "dark")
            self.assertEqual((trial / "theme.txt").read_text(encoding="utf-8"), "dark")

    def test_autostart_uses_original_key_and_preference_not_update_visibility(self):
        tree = ast.parse((ROOT / "student.py").read_text(encoding="utf-8"))
        assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == "AUTOSTART_NAME" for target in node.targets))
        self.assertEqual(assignment.value.value, "GoldenBellEmployee")
        calls = [node for node in tree.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                 and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "set_autostart"]
        self.assertEqual(len(calls), 1)
        self.assertIn("prefs.get('autostart', True)", ast.unparse(calls[0]))


if __name__ == "__main__":
    unittest.main()
