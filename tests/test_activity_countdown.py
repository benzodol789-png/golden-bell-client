"""Activity HUD timing uses server epoch plus monotonic time, never arrival as start."""
import copy
import unittest
from unittest.mock import patch

from activity_countdown import ActivityCountdown, label, local_deadlines
from checkin_countdown import ServerClock


def payload(elapsed=0.0, *, limit=360, **changes):
    real = 1000.0 + limit
    now = 1000.0 + elapsed
    return {"phase": "overdue" if real < now else "running", "event_id": f"fixture-{limit}",
            "activity": "ปวดน้อย", "user_id": "900001", "source_id": "fixture-source",
            "since": "1970-01-01T00:16:40+00:00", "started_at": 1000.0, "limit": limit,
            "deadline": real, "display_deadline": real - 5, "server_now": now,
            "remaining": max(0.0, real - 5 - now), "actual_remaining": real - now,
            "over": real < now, "route_key": "900001:temporary:1", **changes}


def hidden(phase="idle", now=1001):
    return {"phase": phase, "event_id": "", "activity": "", "server_now": now,
            "started_at": None, "limit": None, "deadline": None, "display_deadline": None,
            "remaining": None, "actual_remaining": None, "over": False}


class ActivityCountdownTests(unittest.TestCase):
    def setUp(self):
        self.clock = ServerClock()
        self.model = ActivityCountdown(self.clock)

    def feed(self, elapsed=0, **changes):
        self.assertTrue(self.clock.sample(1000 + elapsed, 200 + elapsed, 200 + elapsed))
        self.assertTrue(self.model.accept(payload(elapsed, **changes), 200 + elapsed))
        return self.model.view(200 + elapsed)

    def test_initial_quotas_show_five_seconds_less_without_changing_real_deadline(self):
        for limit, text in ((360, "05:55"), (480, "07:55"), (1200, "19:55"), (1800, "29:55")):
            with self.subTest(limit=limit):
                view = self.feed(limit=limit)
                self.assertEqual(label(view), text)
                self.assertEqual(view["actual_remaining"], limit)
                self.assertFalse(view["over"])

    def test_uncalibrated_clock_waits_then_uses_absolute_deadline(self):
        self.model.accept(payload(), 201.25)
        waiting = self.model.view(202)
        self.assertEqual(waiting["phase"], "syncing")
        self.assertIsNone(waiting["seconds"])
        self.assertEqual(label(waiting), "--:--")
        self.clock.sample(1002, 201.9, 202.1)
        self.assertEqual(self.model.view(203.25)["seconds"], 352)

    def test_transport_and_tk_queue_delay_are_not_added_to_source_quota(self):
        self.clock.sample(1000, 199.8, 200.2)
        self.model.accept(payload(), 201.25)  # One full second spent in transport.
        view = self.model.view(203.25)  # Two further seconds spent in the UI queue.
        self.assertEqual(view["seconds"], 352)
        self.assertAlmostEqual(view["actual_remaining"], 356.75)
        self.assertEqual(local_deadlines(payload(), 201.25, self.clock, 203.25), (560.0, 555.0))

    def test_visual_warning_boundary_is_actual_ninety_five_seconds(self):
        before = self.feed(264.999)
        self.assertEqual(before["seconds"], 91)
        self.assertFalse(before["warning"])
        boundary = self.feed(265)
        self.assertEqual(boundary["seconds"], 90)
        self.assertEqual(boundary["actual_remaining"], 95)
        self.assertTrue(boundary["warning"])
        self.assertFalse(boundary["over"])

    def test_visual_zero_never_declares_overdue_five_seconds_early(self):
        for elapsed, actual, over in ((355, 5, False), (359.9, 0.1, False), (360, 0, False), (360.001, -0.001, True)):
            with self.subTest(elapsed=elapsed):
                view = self.feed(elapsed)
                self.assertEqual(view["seconds"], 0)
                self.assertAlmostEqual(view["actual_remaining"], actual)
                self.assertEqual(view["over"], over)
                self.assertEqual(view["phase"], "overdue" if over else "running")

    def test_return_stops_and_same_event_replay_cannot_reopen(self):
        self.feed()
        self.assertTrue(self.model.accept(hidden(), 201))
        self.assertFalse(self.model.view(201)["visible"])
        self.assertFalse(self.model.accept(payload(2), 202))
        self.assertTrue(self.model.accept(payload(2, event_id="new-activity"), 202))
        self.assertTrue(self.model.view(202)["visible"])

    def test_unavailable_and_disconnect_hide_without_inventing_return(self):
        self.feed()
        self.assertTrue(self.model.accept(hidden("unavailable"), 201))
        self.assertEqual(self.model.view(201)["phase"], "unavailable")
        self.assertTrue(self.model.accept(payload(2), 202))
        self.model.disconnect()
        self.assertFalse(self.model.view(202)["visible"])
        self.assertTrue(self.model.accept(payload(3), 203))
        self.assertTrue(self.model.view(203)["visible"])

    def test_stale_heartbeat_and_stale_clock_have_distinct_safe_views(self):
        self.feed()
        self.assertTrue(self.model.view(205)["visible"])
        self.assertFalse(self.model.view(205.01)["visible"])
        self.assertTrue(self.model.accept(payload(121), 321))
        self.assertEqual(self.model.view(321)["phase"], "syncing")
        self.clock.sample(1121, 321, 321)
        self.assertEqual(self.model.view(321)["seconds"], 234)

    def test_wall_clock_jump_does_not_change_monotonic_countdown(self):
        self.feed()
        with patch("time.time", return_value=10**12):
            self.assertEqual(self.model.view(201)["seconds"], 354)
        with patch("time.time", return_value=-10**12):
            self.assertEqual(self.model.view(202)["seconds"], 353)

    def test_bad_packet_cannot_reset_deadline_or_refresh_valid_data(self):
        self.feed()
        good = copy.deepcopy(self.model.payload)
        for bad in (None, {}, payload(1, deadline=1361), payload(1, display_deadline=1350),
                    payload(1, remaining=360), payload(1, limit=True), payload(1, actual_remaining=float("nan")),
                    payload(1, phase="overdue"), payload(1, user_id="unknown"), payload(-1)):
            with self.subTest(bad=bad):
                self.assertFalse(self.model.accept(bad, 204))
                self.assertEqual(self.model.payload, good)
        self.assertFalse(self.model.view(205.01)["visible"])

    def test_route_clear_preserves_shared_clock_but_removes_activity(self):
        self.feed()
        offset = self.clock.offset
        self.model.clear()
        self.assertFalse(self.model.view(201)["visible"])
        self.assertEqual(self.clock.offset, offset)
        self.assertIsNone(local_deadlines({}, 201, self.clock))


if __name__ == "__main__":
    unittest.main()
