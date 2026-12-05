"""Actual employee event handlers and popup clocks, without GUI/network/audio."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import activity_countdown
import checkin_countdown
from test_activity_countdown import authoritative_clock


def payload(**changes):
    return {"phase": "running", "event_id": "meal-episode", "activity": "กินข้าว", "user_id": "900001",
            "source_id": "test-source", "since": "original-time", "started_at": 1000.0, "limit": 1800,
            "deadline": 2800.0, "display_deadline": 2795.0, "server_now": 1000.0,
            "remaining": 1795.0, "actual_remaining": 1800.0, "over": False,
            "route_key": "900001:online:1", **changes}


class EmployeeActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "student.py"
        names = {"on_activity_timer", "on_break_warning", "on_break_warning_clear", "on_source_route_changed",
                 "checkin_connection_changed", "_break_deadlines", "_break_tick", "show_break_popup",
                 "_break_clock_payload", "_update_break_clock", "close_break_popup", "_fmt_mmss", "_fmt_span"}
        nodes = [node for node in ast.parse(path.read_text(encoding="utf-8-sig")).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
        assert len(nodes) == len(names)
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec")

    def setUp(self):
        self.now, self.callbacks = 200.0, []
        self.root = Mock()
        self.root.after.side_effect = self.schedule
        self.root.winfo_screenwidth.return_value = 1920
        self.root.winfo_screenheight.return_value = 1080
        self.clock = checkin_countdown.ServerClock()
        self.model = activity_countdown.ActivityCountdown(self.clock)
        self.overlay = Mock()
        self.overlay.receive.side_effect = self.model.accept
        self.overlay.clear.side_effect = self.model.clear
        self.scope = checkin_countdown.SourceScope()
        self.scope.accept({"route_key": "900001:online:1", "server_now": 999})
        self.window = Mock()
        self.window.winfo_exists.return_value = True
        self.window.winfo_reqwidth.return_value = 600
        self.window.winfo_reqheight.return_value = 400
        self.window.winfo_width.return_value = 600
        self.window.winfo_height.return_value = 400
        self.window.winfo_screenwidth.return_value = 1920
        self.window.winfo_screenheight.return_value = 1080
        self.window.destroy.side_effect = lambda: setattr(self.window.winfo_exists, "return_value", False)
        self.tk = Mock(TclError=RuntimeError)
        self.tk.Toplevel.return_value = self.window
        self.tk.PhotoImage.side_effect = OSError("No assets needed")
        self.state = {"connected": True}
        self.break_state = {"win": None, "img": None, "tick": None, "deadline": 0.0, "activity": "",
                            "key": None, "acked": None, "acked_over": False, "over": False,
                            "alert": None, "received_at": None}
        self.ns = {"root": self.root, "tk": self.tk, "math": math,
                   "time": SimpleNamespace(monotonic=lambda: self.now,
                                           time=Mock(side_effect=AssertionError("No wall-clock countdown"))),
                   "activity_countdown": activity_countdown, "checkin_countdown": checkin_countdown,
                   "activity_overlay": self.overlay, "activity_timer": self.model, "checkin_clock": self.clock,
                   "checkin_timer": Mock(), "checkin_sync": {"generation": 1},
                   "state": self.state, "source_scope": self.scope, "break_state": self.break_state,
                   "checkin_state": {}, "render_checkin_timer": Mock(), "close_checkin_popup": Mock(),
                   "play_break_alert": Mock(), "stop_break_alert": Mock(),
                   "C": {key: key for key in ("bg", "muted", "red", "amber")},
                   "GoldButton": Mock(), "resource_path": lambda name: name, "_icon": None}
        exec(self.code, self.ns)

    def schedule(self, delay, callback, *args):
        token = f"timer-{len(self.callbacks)}"
        self.callbacks.append((delay, callback, args, token))
        return token

    def drain_ui(self):
        while any(item[0] == 0 for item in self.callbacks):
            item = next(item for item in self.callbacks if item[0] == 0)
            self.callbacks.remove(item)
            item[1](*item[2])

    def test_activity_timer_captures_receive_time_and_never_opens_popup_or_sounds(self):
        self.clock.sample(1000, 200, 200)
        self.ns["on_activity_timer"](payload())
        self.now = 203.0
        self.drain_ui()
        self.overlay.receive.assert_called_once_with(payload(), 200.0)
        self.assertEqual(self.model.view(self.now)["seconds"], 1792)
        self.tk.Toplevel.assert_not_called()
        self.ns["play_break_alert"].assert_not_called()

    def test_timer_waits_for_route_then_rejects_retired_route_and_old_connection(self):
        self.ns["on_activity_timer"](payload(route_key="900001:temporary:2"))
        self.drain_ui()
        self.overlay.receive.assert_not_called()
        self.ns["on_source_route_changed"]({"route_key": "900001:temporary:2", "server_now": 1000})
        self.drain_ui()
        self.assertIsNotNone(self.model.payload)
        self.overlay.clear.assert_not_called()
        self.ns["on_activity_timer"](payload(server_now=1001))
        self.drain_ui()
        self.assertEqual(self.overlay.receive.call_count, 1)
        self.ns["on_activity_timer"](payload(route_key="900001:temporary:2"))
        self.ns["checkin_connection_changed"](False)
        self.drain_ui()
        self.assertIsNotNone(self.model.payload)
        self.assertFalse(self.model.connected)
        self.assertTrue(self.model.view(206)["visible"])
        self.assertEqual(self.overlay.receive.call_count, 1)

    def test_confirmed_return_hides_timer_without_changing_checkin_or_sounding(self):
        self.ns["on_activity_timer"](payload())
        self.drain_ui()
        self.ns["on_activity_timer"](payload(phase="idle", event_id="", server_now=1001, started_at=None,
            limit=None, deadline=None, display_deadline=None, remaining=None, actual_remaining=None))
        self.drain_ui()
        self.assertFalse(self.model.view(self.now)["visible"])
        self.ns["checkin_timer"].reset.assert_not_called()
        self.ns["play_break_alert"].assert_not_called()

    def test_break_popup_uses_receive_time_and_absolute_display_deadline(self):
        alert = payload(server_now=2705.0, remaining=90.0, actual_remaining=95.0)
        self.clock.sample(2705, 200, 200)
        self.ns["on_break_warning"](alert)
        self.now = 203.25
        self.drain_ui()
        self.assertEqual(self.break_state["received_at"], 200.0)
        self.assertEqual(self.break_state["deadline"], 290.0)
        self.assertIn("1:27", self.window.info_label.config.call_args.kwargs["text"])
        self.ns["play_break_alert"].assert_called_once_with("กินข้าว")

    def test_popup_sync_uses_server_deadline_and_does_not_double_subtract_five(self):
        self.clock.sample(2705.0, 199.8, 200.0)
        real, display = self.ns["_break_deadlines"](payload(server_now=2705), 200, 200)
        self.assertAlmostEqual(real, 294.9)
        self.assertAlmostEqual(display, 289.9)
        self.assertEqual(real - display, 5.0)
        self.assertEqual(self.ns["_break_deadlines"]({"remaining": 95.25}, 200, 203), (295.25, 290.25))

    def test_display_zero_is_not_real_overdue_and_over_warning_only_sounds_once(self):
        alert = payload(server_now=2796.0, remaining=0.0, actual_remaining=4.0)
        self.clock.sample(2796, 200, 200)
        self.ns["show_break_popup"](alert, 200)
        self.assertIn("เหลืออีก 0:00", self.window.info_label.config.call_args.kwargs["text"])
        self.assertEqual(self.window.info_label.config.call_args.kwargs["fg"], "amber")
        self.now = 205.0
        overdue = payload(phase="overdue", server_now=2801.0, remaining=0.0, actual_remaining=-1.0, over=True)
        self.ns["show_break_popup"](overdue, 205)
        self.assertIn("เกินเวลามาแล้ว 0:01", self.window.info_label.config.call_args.kwargs["text"])
        self.ns["show_break_popup"](overdue, 205)
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)
        self.assertGreaterEqual(self.root.after_cancel.call_count, 2)
        self.ns["close_break_popup"](acked=True)
        self.ns["show_break_popup"](overdue, 205)
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)

    def test_acknowledging_near_warning_keeps_hud_and_allows_real_overdue_once(self):
        alert = payload(server_now=2705.0, remaining=90.0, actual_remaining=95.0)
        self.clock.sample(2705, 200, 200)
        self.ns["show_break_popup"](alert, 200)
        self.ns["close_break_popup"](acked=True)
        self.overlay.clear.assert_not_called()
        self.ns["show_break_popup"](alert, 200)
        self.assertEqual(self.ns["play_break_alert"].call_count, 1)
        self.now = 296
        self.window.winfo_exists.return_value = True
        self.ns["show_break_popup"](payload(phase="overdue", server_now=2801.0, remaining=0.0,
                                             actual_remaining=-1.0, over=True), 296)
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)

    def test_one_time_warning_survives_unsynced_clock_without_inventing_numeric_time(self):
        alert = payload(server_now=2705.0, remaining=90.0, actual_remaining=95.0)
        self.ns["show_break_popup"](alert, 200)
        self.assertIn("กำลังเทียบเวลา", self.window.info_label.config.call_args.kwargs["text"])
        self.assertIsNone(self.break_state["deadline"])
        self.ns["play_break_alert"].assert_called_once()
        self.now = 203
        self.clock.sample(2708, 203, 203)
        self.ns["_break_tick"]()
        self.assertIn("1:27", self.window.info_label.config.call_args.kwargs["text"])
        self.ns["play_break_alert"].assert_called_once()

    def test_malformed_absolute_clock_does_not_open_or_sound_and_real_durations_keep_seconds(self):
        self.ns["show_break_popup"](payload(display_deadline=2780), 200)
        self.tk.Toplevel.assert_not_called()
        self.ns["play_break_alert"].assert_not_called()
        self.assertEqual(self.ns["_fmt_span"](3672), "1 ชม. 1 น. 12 วิ")
        self.assertEqual(self.ns["_fmt_span"](2112), "35 น. 12 วิ")

    def test_timer_proof_refines_open_popup_without_reopening_sound_or_received_time_reset(self):
        alert = payload(server_now=2705.0, remaining=95.0, actual_remaining=95.0)
        self.clock.sample(2705, 200, 200)
        self.ns["show_break_popup"](alert, 200)
        original = dict(alert)
        self.now = 201
        clock = authoritative_clock(payload())
        self.ns["on_activity_timer"](payload(server_now=2706, remaining=89, actual_remaining=94, clock=clock))
        self.drain_ui()
        self.assertEqual(self.break_state["received_at"], 200)
        self.assertEqual(self.break_state["deadline"], 289)
        self.assertEqual({key: self.break_state["alert"][key] for key in original}, original)
        self.assertIn("1:28", self.window.info_label.config.call_args.kwargs["text"])
        self.tk.Toplevel.assert_called_once()
        self.ns["play_break_alert"].assert_called_once()
        self.ns["show_break_popup"](alert, 201)  # An old-format repeat cannot discard retained proof.
        self.assertEqual(self.break_state["alert"]["clock"], clock)
        self.assertEqual(self.break_state["deadline"], 289)
        self.ns["play_break_alert"].assert_called_once()

    def test_silent_proof_preserves_ack_but_separate_corrected_overdue_warning_can_ring_once(self):
        alert = payload(server_now=2705, remaining=95, actual_remaining=95)
        self.clock.sample(2705, 200, 200)
        self.ns["show_break_popup"](alert, 200)
        self.ns["close_break_popup"](acked=True)
        ack = self.break_state["acked"]
        self.now = 201
        clock = authoritative_clock(payload())
        self.ns["on_activity_timer"](payload(server_now=2706, remaining=89, actual_remaining=94, clock=clock))
        self.drain_ui()
        self.assertIsNone(self.break_state["win"])
        self.assertEqual(self.break_state["acked"], ack)
        self.assertFalse(self.break_state["acked_over"])
        self.tk.Toplevel.assert_called_once()
        self.ns["play_break_alert"].assert_called_once()
        self.now = 294.5
        self.window.winfo_exists.return_value = True
        # Bot deadline passed, but all original/raw fields still say not overdue.
        overdue = payload(server_now=2799.5, remaining=0.5, actual_remaining=0.5, clock=clock)
        self.assertFalse(overdue["over"])
        self.ns["show_break_popup"](overdue, self.now)
        self.assertTrue(self.break_state["over"])
        self.assertEqual(self.window.info_label.config.call_args.kwargs["fg"], "red")
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)
        self.ns["show_break_popup"](overdue, self.now)
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)

    def test_invalid_proof_cannot_open_popup_or_replace_its_clock(self):
        clock = authoritative_clock(payload())
        alert = payload(server_now=2705, remaining=95, actual_remaining=95, clock=clock)
        self.clock.sample(2705, 200, 200)
        bad = dict(alert, clock={**clock, "user_id": "900002"})
        self.ns["show_break_popup"](bad, 200)
        self.tk.Toplevel.assert_not_called()
        self.ns["show_break_popup"](alert, 200)
        self.ns["show_break_popup"](dict(alert, clock=authoritative_clock(payload(), 2)), 201)
        self.assertEqual(self.break_state["alert"]["clock"], clock)
        self.ns["play_break_alert"].assert_called_once()

    def test_valid_proof_waits_for_clock_sync_without_losing_the_single_popup(self):
        alert = payload(server_now=2705, remaining=95, actual_remaining=95,
                        clock=authoritative_clock(payload(), 2.75))
        self.ns["show_break_popup"](alert, 200)
        self.assertIn("กำลังเทียบเวลา", self.window.info_label.config.call_args.kwargs["text"])
        self.clock.sample(2708, 203, 203)
        self.now = 203
        self.ns["_break_tick"]()
        self.assertIn("1:25", self.window.info_label.config.call_args.kwargs["text"])
        self.ns["play_break_alert"].assert_called_once()

    def test_route_change_discards_old_proof_so_same_raw_id_can_warn_for_new_source(self):
        old = payload(server_now=2705, remaining=95, actual_remaining=95,
                      clock=authoritative_clock(payload()))
        self.clock.sample(2705, 200, 200)
        self.ns["on_break_warning"](old)
        self.drain_ui()
        self.assertIsNotNone(self.break_state["win"])
        self.ns["on_source_route_changed"]({"route_key": "900001:temporary:2", "server_now": 2706})
        self.drain_ui()
        self.assertIsNone(self.break_state["alert"])
        self.assertIsNone(self.break_state["received_at"])
        self.assertEqual(self.break_state["deadline"], 0)
        changed = payload(server_now=2706, remaining=94, actual_remaining=94,
                          source_id="new-source", route_key="900001:temporary:2")
        changed["clock"] = authoritative_clock(changed, 2)
        self.window.winfo_exists.return_value = True
        self.now = 201
        self.ns["on_break_warning"](changed)
        self.drain_ui()
        self.assertIsNotNone(self.break_state["win"])
        self.assertEqual(self.break_state["alert"]["clock"], changed["clock"])
        self.assertEqual(self.tk.Toplevel.call_count, 2)
        self.assertEqual(self.ns["play_break_alert"].call_count, 2)
        self.ns["on_break_warning"](old)  # Retired-route packets stay discarded.
        self.drain_ui()
        self.assertEqual(self.tk.Toplevel.call_count, 2)
        self.assertEqual(self.break_state["alert"]["route_key"], "900001:temporary:2")

    def test_explicit_break_clear_removes_popup_proof_without_resetting_checkin(self):
        alert = payload(server_now=2705, remaining=95, actual_remaining=95,
                        clock=authoritative_clock(payload()))
        self.clock.sample(2705, 200, 200)
        self.ns["on_break_warning"](alert)
        self.drain_ui()
        self.ns["on_break_warning_clear"]({"route_key": alert["route_key"]})
        self.drain_ui()
        self.assertIsNone(self.break_state["win"])
        self.assertIsNone(self.break_state["alert"])
        self.assertIsNone(self.break_state["received_at"])
        self.assertEqual(self.break_state["deadline"], 0)
        self.ns["checkin_timer"].reset.assert_not_called()
        self.ns["play_break_alert"].assert_called_once()


if __name__ == "__main__":
    unittest.main()
