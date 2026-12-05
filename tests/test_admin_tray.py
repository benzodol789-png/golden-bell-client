"""Admin tray lifecycle without importing the application, Tk or networking."""
import ast
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "admin.py"


class AdminTrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = {"show_window", "hide_window", "quit_app", "_disconnect_and_close", "setup_tray",
                 "admin_restart_args", "restored_admin_argument",
                 "apply_admin_update", "connect_worker", "reconnect_watchdog", "connect", "disconnect", "connect_error"}
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        for function in functions:
            function.decorator_list = []
        cls.code = compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec")

    def setUp(self):
        self.root, self.tray, self.sio = Mock(), Mock(), Mock()
        self.tray.running = True
        self.sio.connected = False
        self.sio.reconnection = True
        self.stop = threading.Event()
        self.state = {"connected": True, "room": "Existing room", "last_url": "fixture-url",
                      "watchdog": False, "worker_running": False, "members_cache": {"members": [{"name": "Fixture"}]}}
        self.threads = Mock()
        self.updater = SimpleNamespace(before_restart=[], restart_failed=[], restart_args=None, APP_VERSION="fixture")
        self.original_update = Mock(return_value="fixture-result")
        self.ns = {"root": self.root, "tray_icon": self.tray, "sio": self.sio,
                   "shutdown_event": self.stop, "state": self.state, "threading": self.threads,
                   "updater": self.updater, "_apply_and_restart": self.original_update,
                   "APP_NAME": "Fixture Admin", "START_HIDDEN": False, "SILENT_UPDATE": False,
                   "CLIENT_CONFIG": SimpleNamespace(ready=True, server_url="fixture-url"),
                   "candidate_urls": Mock(return_value=["http://127.0.0.1:1"]), "ACCESS_CODE": "test-only",
                   "set_status": Mock(), "show_lobby": Mock(), "addr_label": Mock(),
                   "MY_IP": "127.0.0.1", "PORT": 1, "C": {"red": "red", "amber": "amber"}}
        exec(self.code, self.ns)

    def test_close_hides_without_leaving_room_or_touching_network(self):
        cached = self.state["members_cache"]
        self.ns["hide_window"]()
        self.ns["hide_window"]()
        self.assertTrue(self.state["hidden"])
        self.assertEqual(self.state["room"], "Existing room")
        self.assertIs(self.state["members_cache"], cached)
        self.assertTrue(self.state["connected"])
        self.assertEqual(self.root.withdraw.call_count, 2)
        self.tray.notify.assert_called_once()
        self.root.destroy.assert_not_called()
        self.assertEqual(self.sio.mock_calls, [])

    def test_missing_tray_keeps_window_reachable_in_taskbar(self):
        self.tray.running = False
        self.ns["hide_window"]()
        self.root.iconify.assert_called_once_with()
        self.root.withdraw.assert_not_called()
        self.assertFalse(self.state["hidden"])
        self.assertEqual(self.sio.mock_calls, [])

    def test_show_restores_window_without_rejoining_or_reconnecting(self):
        self.state["hidden"] = True
        self.ns["show_window"]()
        self.root.deiconify.assert_called_once_with()
        self.root.lift.assert_called_once_with()
        self.assertFalse(self.state["hidden"])
        self.assertEqual(self.state["room"], "Existing room")
        self.assertEqual(self.sio.mock_calls, [])

    def test_tray_menu_actions_are_queued_to_tk(self):
        self.ns["setup_tray"]()
        self.root.protocol.assert_called_once_with("WM_DELETE_WINDOW", self.ns["hide_window"])
        items = self.tray.start.call_args.args[0]
        self.assertEqual(len(items), 3)
        self.assertTrue(items[0][2]["default"])
        items[0][1]()
        self.root.after.assert_called_with(0, self.ns["show_window"])
        self.root.deiconify.assert_not_called()
        items[-1][1]()
        self.root.after.assert_called_with(0, self.ns["quit_app"])
        self.assertFalse(self.stop.is_set())

    def test_hidden_update_and_failed_restart_keep_tray_accessible(self):
        self.ns["START_HIDDEN"] = True
        self.ns["setup_tray"]()
        self.root.withdraw.assert_called_once_with()
        self.assertEqual(self.updater.restart_args(), ["--tray", "--restore-admin-room", "Existing room"])
        for hook in self.updater.before_restart:
            hook()
        self.tray.hide_now.assert_called_once_with()
        for hook in self.updater.restart_failed:
            hook()
        self.tray.show_again.assert_called_once_with()
        self.assertFalse(self.stop.is_set())
        self.ns["show_window"]()
        self.assertEqual(self.updater.restart_args(), ["--restore-admin-room", "Existing room"])

    def test_hidden_start_falls_back_to_taskbar_without_tray(self):
        self.ns["START_HIDDEN"] = True
        self.tray.running = False
        self.ns["setup_tray"]()
        self.root.iconify.assert_called_once_with()
        self.assertEqual(self.updater.restart_args(), ["--restore-admin-room", "Existing room"])

    def test_update_restores_only_explicit_own_session_and_preserves_room_spaces(self):
        self.state["admin_name"] = "Fixture admin"
        self.ns["SILENT_UPDATE"] = True
        args = self.ns["admin_restart_args"]()
        self.assertEqual(self.ns["restored_admin_argument"]("--restore-admin-room", args), "Existing room")
        self.assertEqual(self.ns["restored_admin_argument"]("--restore-admin-name", args), "Fixture admin")
        self.ns["SILENT_UPDATE"] = False
        self.assertEqual(self.ns["restored_admin_argument"]("--restore-admin-room", ["--restore-admin-room", "Not restored"]), "")
        self.assertEqual(self.ns["restored_admin_argument"]("--restore-admin-room", ["--interactive-update", "--restore-admin-room", "Manual update room"]), "Manual update room")

    def test_first_upgrade_or_incomplete_restore_args_never_borrows_employee_room(self):
        self.ns["SILENT_UPDATE"] = True
        for args in ([], ["--restore-admin-room"], ["--restore-admin-room", "--tray"]):
            self.assertEqual(self.ns["restored_admin_argument"]("--restore-admin-room", args), "")
        self.state["room"] = None
        self.assertNotIn("--restore-admin-room", self.ns["admin_restart_args"]())

    def test_exit_is_idempotent_and_stops_reconnection_before_worker(self):
        self.ns["quit_app"]()
        self.ns["quit_app"]()
        self.assertTrue(self.stop.is_set())
        self.assertFalse(self.sio.reconnection)
        self.assertFalse(self.state["connected"])
        self.tray.stop.assert_called_once_with()
        self.threads.Thread.assert_called_once_with(target=self.ns["_disconnect_and_close"], daemon=True)
        self.threads.Thread.return_value.start.assert_called_once_with()
        self.root.destroy.assert_not_called()
        self.ns["_disconnect_and_close"]()
        self.sio.shutdown.assert_called_once_with()
        self.root.after.assert_called_with(0, self.root.destroy)

    def test_cleanup_falls_back_and_always_queues_window_destruction(self):
        self.sio.shutdown.side_effect = RuntimeError("fixture")
        self.sio.disconnect.side_effect = RuntimeError("fixture")
        self.ns["_disconnect_and_close"]()
        self.sio.disconnect.assert_called_once_with()
        self.root.after.assert_called_once_with(0, self.root.destroy)

    def test_shutdown_blocks_network_handlers_retry_and_watchdog(self):
        self.stop.set()
        self.ns["connect"]()
        self.ns["disconnect"]()
        self.ns["connect_error"]({"message": "fixture"})
        self.ns["connect_worker"]()
        self.ns["reconnect_watchdog"]()
        self.ns["show_window"]()
        self.ns["hide_window"]()
        self.root.after.assert_not_called()
        self.threads.Thread.assert_not_called()
        self.ns["candidate_urls"].assert_not_called()
        self.assertEqual(self.sio.mock_calls, [])

    def test_connect_finishing_after_exit_is_disconnected(self):
        self.sio.connect.side_effect = lambda *args, **kwargs: self.stop.set()
        self.ns["connect_worker"]()
        self.sio.connect.assert_called_once()
        self.sio.disconnect.assert_called_once_with()
        self.assertFalse(self.state["worker_running"])

    def test_failed_connect_after_exit_never_retries(self):
        def fail(*args, **kwargs):
            self.stop.set()
            raise OSError("fixture")
        self.sio.connect.side_effect = fail
        self.ns["connect_worker"]()
        self.sio.connect.assert_called_once()
        self.assertFalse(self.state["worker_running"])

    def test_live_disconnect_still_queues_one_reconnect_watchdog(self):
        self.ns["disconnect"]()
        self.ns["disconnect"]()
        self.threads.Thread.assert_called_once_with(target=self.ns["reconnect_watchdog"], daemon=True)

    def test_exit_cancels_already_queued_updater_swap(self):
        self.ns["setup_tray"]()
        self.assertEqual(self.updater.apply_and_restart("fixture.exe"), "fixture-result")
        self.original_update.assert_called_once_with("fixture.exe")
        self.stop.set()
        self.assertIsNone(self.updater.apply_and_restart("later.exe"))
        self.original_update.assert_called_once()


if __name__ == "__main__":
    unittest.main()
