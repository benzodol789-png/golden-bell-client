"""Real countdown state and extracted UI handlers: no Tk, audio or network."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from checkin_countdown import CheckinCountdown, ServerClock, label, local_deadline
import checkin_countdown


def payload(**extra):
    return {"round": 1, "alert_id": "fixture|round1|returned", "phase": "running",
            "server_now": 1000.0, "deadline": 1600.0, "remaining": 600.0,
            "started_at": 1000.0, "reminder_at": 1420.0, **extra}


class CountdownTests(unittest.TestCase):
    def setUp(self):
        self.clock = ServerClock()
        self.timer = CheckinCountdown(self.clock)

    def test_old_server_without_event_has_no_countdown(self):
        self.assertEqual(label(self.timer.view(200)), "")
        self.timer.disconnect()
        self.assertEqual(label(self.timer.view(201)), "")

    def test_waiting_then_silent_per_second_countdown_keeps_fractions(self):
        self.assertTrue(self.timer.accept(payload(phase="waiting", alert_id="waiting",
            deadline=None, remaining=None, started_at=None, reminder_at=None), 200))
        self.assertEqual(self.timer.view(200)["phase"], "waiting")
        self.assertIsNone(self.timer.view(200)["seconds"])
        self.assertTrue(self.timer.accept(payload(server_now=1000.2, remaining=599.8), 200.2))
        self.assertEqual(self.timer.view(200.2)["seconds"], 600)
        self.assertEqual(self.timer.view(201.2)["seconds"], 599)
        self.assertIn("09:59", label(self.timer.view(201.2)))

    def test_tk_queue_delay_is_not_added_to_remaining_time(self):
        self.timer.accept(payload(remaining=179.8, deadline=1179.8), 200)
        self.assertEqual(self.timer.view(202.3)["seconds"], 178)
        self.assertAlmostEqual(local_deadline(payload(remaining=179.8), 200), 379.8)

    def test_round_trip_clock_offset_compensates_delivery_delay(self):
        self.assertTrue(self.clock.sample(1000, 199.8, 200.2))
        self.timer.accept(payload(server_now=1001, remaining=599), 201.3)
        self.assertEqual(self.clock.offset, 800)
        self.assertEqual(self.timer.view(201.5)["seconds"], 599)
        self.assertEqual(local_deadline(payload(), 201.3, self.clock, 201.5), 800)

    def test_bad_clock_samples_cannot_change_valid_offset(self):
        self.clock.sample(1000, 199.8, 200.2)
        for sample in ((float("nan"), 201, 202), (1001, 203, 202), (1001, 201, 205),
                       (True, 201, 202), (1001, 201, 202)):
            self.assertFalse(self.clock.sample(*sample))
            self.assertEqual(self.clock.offset, 800)

    def test_old_clock_sample_falls_back_to_current_event(self):
        self.clock.sample(1000, 199.8, 200.2)
        self.assertAlmostEqual(local_deadline(payload(remaining=10.5), 400, self.clock, 400), 410.5)

    def test_stale_and_disconnected_data_never_claim_completion(self):
        self.timer.accept(payload(), 200)
        self.assertEqual(self.timer.view(205)["phase"], "running")
        self.assertEqual(self.timer.view(205.01)["phase"], "unavailable")
        self.timer.disconnect()
        self.assertEqual(self.timer.view(201)["phase"], "unavailable")
        self.timer.accept(payload(server_now=1002, remaining=598), 202)
        self.assertEqual(self.timer.view(202)["phase"], "running")

    def test_zero_requires_server_expiry_or_receipt_evidence(self):
        self.timer.accept(payload(deadline=1001, remaining=1), 200)
        self.assertEqual(self.timer.view(201)["phase"], "awaiting")
        self.timer.accept(payload(phase="expired", deadline=1001, remaining=0, server_now=1001), 201)
        self.assertEqual(self.timer.view(201)["phase"], "expired")
        self.assertEqual(self.timer.view(300)["phase"], "expired")

    def test_duplicate_and_delayed_events_cannot_restart_deadline(self):
        self.timer.accept(payload(), 200)
        self.assertTrue(self.timer.accept(payload(server_now=1001, remaining=599), 201))
        self.assertFalse(self.timer.accept(payload(), 202))
        self.assertFalse(self.timer.accept(payload(server_now=1002, deadline=1602), 202))
        self.assertEqual(self.timer.view(202)["seconds"], 598)

    def test_green_latch_stops_clock_and_rejects_same_call_replay(self):
        self.timer.accept(payload(), 200)
        self.timer.complete("fixture|round1|returned", 2)
        self.assertEqual(self.timer.view(201)["phase"], "running")
        self.timer.complete("previous-shift", 1)
        self.assertEqual(self.timer.view(201)["phase"], "running")
        self.timer.complete("fixture|round1|returned", 1)
        self.assertEqual(self.timer.view(201)["phase"], "completed")
        self.assertEqual(label(self.timer.view(201)), "")
        self.assertFalse(self.timer.accept(payload(server_now=1002, remaining=598), 202))
        self.assertTrue(self.timer.accept(payload(round=2, alert_id="next-round", server_now=1003,
            deadline=1603, remaining=600), 203))

    def test_invalid_payloads_leave_good_state_intact(self):
        self.timer.accept(payload(), 200)
        for broken in (None, {}, payload(round=True), payload(round=5), payload(phase="checked"),
                       payload(server_now=float("nan")), payload(deadline=None),
                       payload(remaining=-1), payload(alert_id="")):
            self.assertFalse(self.timer.accept(broken, 201))
            self.assertEqual(self.timer.view(201)["seconds"], 599)


class SilentTimerUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "student.py"
        names = {"render_checkin_timer", "on_checkin_timer", "on_checkin_alert", "on_members_status",
                 "checkin_connection_changed", "tick_checkin_timer", "sync_checkin_clock"}
        nodes = [node for node in ast.parse(path.read_text(encoding="utf-8-sig")).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec")

    def setUp(self):
        self.now = 200.0
        self.queue = []
        self.root = Mock()
        self.root.after.side_effect = lambda delay, callback, *args: self.queue.append((callback, args))
        self.clock = ServerClock()
        self.timer = CheckinCountdown(self.clock)
        self.state = {"connected": True, "name": "Fixture", "room": "Room", "members_cache": None}
        self.ns = {"root": self.root, "time": SimpleNamespace(monotonic=lambda: self.now),
            "state": self.state, "checkin_clock": self.clock, "checkin_timer": self.timer,
            "checkin_sync": {"generation": 1, "busy": False, "next_at": 999},
            "checkin_countdown": checkin_countdown, "my_timer": Mock(),
            "C": {"gold_light": "gold", "muted": "gray"}, "show_checkin_popup": Mock(),
            "status_info": {"people": {}, "round": 1}, "member_tree": Mock(),
            "render_members": Mock(), "render_my_checkin": Mock(), "sio": Mock(),
            "threading": Mock(), "tk": SimpleNamespace(TclError=RuntimeError)}
        exec(self.code, self.ns)

    def drain(self):
        while self.queue:
            callback, args = self.queue.pop(0)
            callback(*args)

    def test_timer_is_silent_and_uses_receive_time_before_tk_queue(self):
        self.ns["on_checkin_timer"](payload())
        self.now = 202.2
        self.drain()
        self.assertIn("09:58", self.ns["my_timer"].config.call_args.kwargs["text"])
        self.ns["show_checkin_popup"].assert_not_called()
        self.ns["sio"].emit.assert_not_called()

    def test_disconnect_invalidates_queued_timer_and_stops_existing_clock(self):
        self.timer.accept(payload(), 200)
        self.ns["on_checkin_timer"](payload(server_now=1001, remaining=599))
        self.state["connected"] = False
        self.ns["checkin_connection_changed"](False)
        self.drain()
        self.assertEqual(self.timer.view(201)["phase"], "unavailable")
        self.assertEqual(self.timer.payload["server_now"], 1000)

    def test_old_green_row_cannot_complete_new_cycle_without_timer_identity(self):
        self.timer.accept(payload(), 200)
        self.ns["on_members_status"]({"room": "Room", "current_round": 1,
            "people": {"Fixture": {"match": "ok", "rounds": ["green", "gray", "gray"]}}})
        self.drain()
        self.assertEqual(self.timer.view(201)["phase"], "running")
        self.ns["on_checkin_timer"](payload(phase="completed", deadline=None, remaining=None))
        self.drain()
        self.assertEqual(self.timer.view(201)["phase"], "completed")
        self.ns["show_checkin_popup"].assert_not_called()

    def test_popup_handler_passes_receive_time_without_queue_delay(self):
        self.ns["on_checkin_alert"](payload())
        self.now = 203
        self.drain()
        self.ns["show_checkin_popup"].assert_called_once_with(payload(), 200.0)

    def test_tick_updates_label_and_schedules_only_local_one_second_refresh(self):
        self.timer.accept(payload(), 200)
        self.now = 201
        self.ns["tick_checkin_timer"]()
        self.assertIn("09:59", self.ns["my_timer"].config.call_args.kwargs["text"])
        self.root.after.assert_called_once_with(1000, self.ns["tick_checkin_timer"])
        self.ns["threading"].Thread.assert_not_called()
        self.ns["show_checkin_popup"].assert_not_called()

    def test_clock_worker_uses_ack_without_mutating_tk_from_background(self):
        self.ns["sio"].call.return_value = {"server_now": 1000.0}
        self.ns["sync_checkin_clock"]()
        worker = self.ns["threading"].Thread.call_args.kwargs["target"]
        worker()
        self.ns["sio"].call.assert_called_once_with("checkin_clock_sync", timeout=3)
        self.assertIsNone(self.clock.offset)
        self.drain()
        self.assertEqual(self.clock.offset, 800)
        self.assertFalse(self.ns["checkin_sync"]["busy"])


if __name__ == "__main__":
    unittest.main()
