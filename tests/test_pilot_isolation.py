"""Prove the pilot cannot follow releases or overwrite production preferences."""
import ast
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_module(filename):
    spec = importlib.util.spec_from_file_location("isolated_" + filename, ROOT / (filename + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PilotUpdateIsolationTests(unittest.TestCase):
    def setUp(self):
        self.updater = load_module("updater")
        self.root = Mock()
        self.status = Mock()

    def test_startup_force_and_polling_make_no_network_or_install_operations(self):
        with patch("socket.socket") as socket, patch("subprocess.Popen") as process, \
                patch("os.replace") as replace, patch("os.remove") as remove:
            self.updater.cleanup_old()
            self.updater.auto_update(self.root, "production.exe", self.status)
            self.updater.force_update(self.root, "production.exe", self.status)
            can_update = Mock(return_value=True)
            self.updater.watch_for_updates(self.root, "production.exe", self.status, can_update)
            info = self.updater.check_latest()
        socket.assert_not_called()
        process.assert_not_called()
        replace.assert_not_called()
        remove.assert_not_called()
        self.root.after.assert_not_called()
        can_update.assert_not_called()
        self.assertTrue(info["disabled"])
        self.assertEqual(info["assets"], {})
        self.assertEqual(self.status.call_count, 2)

    def test_manual_update_informs_and_reenables_button_without_confirmation(self):
        confirm, error, info, finish = Mock(), Mock(), Mock(), Mock()
        self.updater.start_update_flow(self.root, "production.exe", self.status,
                                       confirm, error, info, finish)
        self.assertEqual(self.root.after.call_args.args[0], 0)
        self.root.after.call_args.args[1]()
        confirm.assert_not_called()
        error.assert_not_called()
        info.assert_called_once()
        finish.assert_called_once_with()

    def test_direct_download_and_restart_cannot_touch_an_existing_binary(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / "production.exe"
            binary.write_bytes(b"production sentinel")
            hooks = [Mock()]
            self.updater.before_restart[:] = hooks
            with self.assertRaises(self.updater.UpdateError):
                self.updater.download({"url": "https://example.invalid/new.exe"}, str(binary))
            with self.assertRaises(self.updater.UpdateError):
                self.updater.apply_and_restart(str(binary))
            with self.assertRaises(self.updater.UpdateError):
                self.updater._preflight(str(binary))
            self.assertEqual(binary.read_bytes(), b"production sentinel")
            self.assertEqual(list(Path(temporary).iterdir()), [binary])
            hooks[0].assert_not_called()

    def test_local_version_and_updater_have_no_network_or_registry_dependency(self):
        self.assertEqual(self.updater.APP_VERSION, "3.6.17-local3")
        self.assertEqual(self.updater.parse_version("v3.6.17-local1"), (3, 6, 17))
        self.assertEqual(self.updater.API_LATEST, "")
        self.assertEqual(self.updater.GITHUB_REPO, "")
        tree = ast.parse((ROOT / "updater.py").read_text(encoding="utf-8"))
        imports = {alias.name.split(".")[0] for node in ast.walk(tree)
                   if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
        self.assertTrue(imports <= {"sys"})


class PilotPreferenceIsolationTests(unittest.TestCase):
    def test_stale_admin_preferences_cannot_erase_employee_timer_state(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            admin = load_module("prefs")
            employee = load_module("prefs")
            self.assertEqual(admin.get("admin_name", ""), "")  # Load an older independent cache.
            self.assertEqual(employee.get("volume", 80), 80)
            timer = {"name": "EMPLOYEE", "activity": {"deadline": 1234}, "attendance": {"reminder_shown": True}}
            employee.set("pilot_timers", timer)
            path = Path(temporary) / "GoldenBellLocalTrial" / "employee-timers.json"
            before = path.read_bytes()
            admin.set("admin_name", "Trial admin")
            admin.set("last_room", "Admin room")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(employee.get("pilot_timers", {}), timer)
            self.assertEqual(load_module("prefs").get("pilot_timers", {}), timer)
            shared = json.loads((path.parent / "prefs.json").read_text(encoding="utf-8"))
            self.assertNotIn("pilot_timers", shared)
            # A subsequent employee preference write also leaves the independent timer intact.
            employee.set("volume", 45)
            self.assertEqual(path.read_bytes(), before)

    def test_first_launch_never_inherits_production_name_or_room(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            production = Path(temporary) / "GoldenBell"
            production.mkdir()
            old = production / "prefs.json"
            old.write_text(json.dumps({"last_room": "Production room", "admin_name": "Production admin",
                                       "volume": 11, "autostart": True}), encoding="utf-8")
            old_bytes = old.read_bytes()
            prefs = load_module("prefs")
            self.assertEqual(prefs.get("last_room", ""), "")
            self.assertEqual(prefs.get("admin_name", ""), "")
            self.assertEqual(prefs.get("volume", 80), 80)
            prefs.set("volume", 50)
            prefs.set("last_room", "User selected trial room")
            self.assertEqual(old.read_bytes(), old_bytes)
            trial = Path(temporary) / "GoldenBellLocalTrial" / "prefs.json"
            self.assertEqual(json.loads(trial.read_text(encoding="utf-8"))["volume"], 50)
            self.assertEqual(load_module("prefs").get("last_room", ""), "User selected trial room")

    def test_theme_reads_and_writes_only_the_trial_namespace(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {"APPDATA": temporary}):
            production = Path(temporary) / "GoldenBell"
            production.mkdir()
            old = production / "theme.txt"
            old.write_text("light", encoding="utf-8")
            theme = load_module("theme")
            self.assertEqual(theme.load_saved(), "dark")
            self.assertEqual(Path(theme._pref_file()).parent.name, "GoldenBellLocalTrial")
            theme.save("light")
            self.assertEqual(theme.load_saved(), "light")
            theme.save("dark")
            self.assertEqual(old.read_text(encoding="utf-8"), "light")
            self.assertEqual(theme.load_saved(), "dark")


if __name__ == "__main__":
    unittest.main()
