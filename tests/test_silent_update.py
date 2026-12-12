"""Silent update startup must not reveal a window or mute actual work alerts.

Load only the real startup expressions and selected handlers. No Tk instance,
network, tray process, registry access, or executable is started by this suite.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]


def source(name):
    return ast.parse((ROOT / name).read_text(encoding="utf-8-sig"))


def run_nodes(nodes, namespace):
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "pilot-silent-startup", "exec"), namespace)


def functions(name, names, namespace):
    nodes = [node for node in source(name).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in nodes} != set(names):
        raise AssertionError("Expected application handler is missing")
    for node in nodes:
        node.decorator_list = []
    run_nodes(nodes, namespace)


def flags(name, argv):
    nodes = [node for node in source(name).body if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id in {"SILENT_UPDATE", "START_HIDDEN"}
                     for target in node.targets)]
    namespace = {"sys": SimpleNamespace(argv=[name, *argv]),
                 "updater": SimpleNamespace(is_silent_update_launch=lambda: "--silent-update" in argv),
                 "startup_policy": SimpleNamespace(automatic_launch=lambda args: "--autostart" in args)}
    run_nodes(nodes, namespace)
    return namespace


class SilentUpdateTests(unittest.TestCase):
    def test_silent_flag_alone_withdraws_each_root_before_startup(self):
        for name in ("admin.py", "student.py"):
            with self.subTest(role=name):
                ns = flags(name, ["--silent-update"])
                self.assertTrue(ns["SILENT_UPDATE"])
                self.assertTrue(ns["START_HIDDEN"])
                ns["root"] = Mock()
                node = next(node for node in source(name).body if isinstance(node, ast.If)
                            and isinstance(node.test, ast.Name) and node.test.id == "START_HIDDEN"
                            and any(isinstance(n, ast.Attribute) and n.attr == "withdraw"
                                    for n in ast.walk(node)))
                run_nodes([node], ns)
                ns["root"].withdraw.assert_called_once_with()

    def test_normal_and_existing_tray_flags_keep_previous_meaning(self):
        for name in ("admin.py", "student.py"):
            self.assertFalse(flags(name, [])["START_HIDDEN"])
            self.assertFalse(flags(name, [])["SILENT_UPDATE"])
            self.assertTrue(flags(name, ["--tray"])["START_HIDDEN"])
            self.assertFalse(flags(name, ["--tray"])["SILENT_UPDATE"])
        self.assertTrue(flags("student.py", ["--autostart"])["START_HIDDEN"])

    def admin(self, silent=True):
        ns = {"root": Mock(), "tray_icon": Mock(running=True), "state": {},
              "shutdown_event": Mock(), "SILENT_UPDATE": silent, "START_HIDDEN": True,
              "updater": SimpleNamespace(before_restart=[], restart_failed=[], restart_args=None),
              "apply_admin_update": Mock(), "APP_NAME": "Trial", "quit_app": Mock()}
        ns["shutdown_event"].is_set.return_value = False
        functions("admin.py", {"setup_tray", "hide_window", "show_window", "admin_restart_args"}, ns)
        return ns

    def test_admin_silent_start_has_no_balloon_but_later_manual_hide_can_notify(self):
        ns = self.admin()
        ns["setup_tray"]()
        self.assertTrue(ns["state"]["hidden"])
        ns["root"].withdraw.assert_called_once_with()
        ns["tray_icon"].notify.assert_not_called()
        self.assertNotIn("tray_hint", ns["state"])
        ns["show_window"]()
        ns["root"].deiconify.assert_called_once_with()
        ns["hide_window"]()
        ns["tray_icon"].notify.assert_called_once()

    def test_admin_normal_tray_start_keeps_help_balloon(self):
        ns = self.admin(silent=False)
        ns["setup_tray"]()
        ns["tray_icon"].notify.assert_called_once()
        self.assertTrue(ns["state"]["tray_hint"])

    def test_admin_failed_tray_keeps_taskbar_access_without_revealing(self):
        ns = self.admin()
        ns["tray_icon"].running = False
        ns["setup_tray"]()
        ns["root"].iconify.assert_called_once_with()
        ns["root"].deiconify.assert_not_called()
        ns["root"].focus_force.assert_not_called()

    def fallback(self, silent, ready):
        ns = {"START_HIDDEN": True, "SILENT_UPDATE": silent, "root": Mock(),
              "tray_icon": SimpleNamespace(running=ready), "autojoin": {"room": "Room" if ready else ""},
              "name_entry": Mock(), "show_window": Mock(), "state": {"room": None}}
        ns["name_entry"].get.return_value = "Employee" if ready else ""
        functions("student.py", {"clean_name", "entry_name"}, ns)
        node = next(node for node in source("student.py").body if isinstance(node, ast.If)
                    and isinstance(node.test, ast.BoolOp)
                    and any(isinstance(n, ast.Name) and n.id == "SILENT_UPDATE" for n in ast.walk(node.test)))
        run_nodes([node], ns)
        return ns

    def test_employee_silent_update_never_schedules_startup_reveal(self):
        for ready in (True, False):
            ns = self.fallback(silent=True, ready=ready)
            ns["show_window"].assert_not_called()
            ns["root"].after.assert_not_called()

    def test_employee_normal_tray_start_still_helps_missing_identity(self):
        ns = self.fallback(silent=False, ready=False)
        ns["show_window"].assert_called_once_with()

    def test_employee_normal_tray_start_still_reveals_failed_rejoin(self):
        ns = self.fallback(silent=False, ready=True)
        delay, callback = ns["root"].after.call_args.args
        self.assertEqual(delay, 45000)
        callback()
        ns["show_window"].assert_called_once_with()

    def test_employee_can_be_manually_reopened_after_silent_start(self):
        ns = {"root": Mock(), "SILENT_UPDATE": True}
        functions("student.py", {"show_window"}, ns)
        ns["show_window"]()
        ns["root"].deiconify.assert_called_once_with()
        ns["root"].lift.assert_called_once_with()

    def test_silent_start_does_not_suppress_received_attendance_alerts(self):
        alert = {"round": 2, "remaining": 180}
        handler = Mock()
        ns = {"root": Mock(), "SILENT_UPDATE": True,
              "time": SimpleNamespace(monotonic=lambda: 123.0), "pilot_checkin_alert": handler}
        functions("student.py", {"on_checkin_alert"}, ns)
        ns["on_checkin_alert"](alert)
        ns["root"].after.assert_called_once_with(0, handler, alert, 123.0)

    def test_update_restart_hook_preserves_silent_flag_and_normal_visibility(self):
        admin = self.admin()
        admin["setup_tray"]()
        self.assertEqual(admin["updater"].restart_args(), ["--silent-update"])
        admin["SILENT_UPDATE"] = False
        self.assertEqual(admin["updater"].restart_args(), ["--tray"])
        admin["state"]["hidden"] = False
        self.assertEqual(admin["updater"].restart_args(), [])

        node = next(node for node in source("student.py").body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Attribute) and target.attr == "restart_args"
                            for target in node.targets))
        student = {"SILENT_UPDATE": True, "updater": SimpleNamespace(), "root": Mock()}
        student["root"].state.return_value = "withdrawn"
        run_nodes([node], student)
        self.assertEqual(student["updater"].restart_args(), ["--silent-update"])
        student["SILENT_UPDATE"] = False
        self.assertEqual(student["updater"].restart_args(), ["--tray"])
        student["root"].state.return_value = "normal"
        self.assertEqual(student["updater"].restart_args(), [])


if __name__ == "__main__":
    unittest.main()
