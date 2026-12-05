"""Activity HUD timing uses server epoch plus monotonic time, never arrival as start."""
import copy
import math
import unittest
from unittest.mock import patch

from activity_countdown import ActivityCountdown, label, local_deadlines, verified_clock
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


def authoritative_clock(packet, delta=1.0):
    start = packet["started_at"] - delta
    return {"schema": 1, "kind": "bot_success_line", "source_id": packet["source_id"],
            "user_id": packet["user_id"], "activity": packet["activity"],
            "recorded_start": packet["started_at"], "limit": packet["limit"], "started_at": start,
            "deadline": start + packet["limit"], "display_deadline": start + packet["limit"] - 5,
            "evidence": {"source_id": "fictional-collector", "chat_id": -1000000000123,
                         "message_id": 123, "message_date": packet["started_at"]}}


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

    def test_unavailable_and_disconnect_keep_activity_until_confirmed_return(self):
        self.feed()
        self.assertTrue(self.model.accept(hidden("unavailable"), 201))
        self.assertTrue(self.model.view(201)["visible"])
        self.assertTrue(self.model.accept(payload(2), 202))
        self.model.disconnect()
        self.assertTrue(self.model.view(203)["visible"])
        self.assertTrue(self.model.accept(hidden(now=1003), 204))
        self.assertFalse(self.model.view(204)["visible"])

    def test_active_timer_survives_stale_heartbeat_and_disconnect_until_return(self):
        self.feed()
        self.assertTrue(self.model.view(205)["visible"])
        self.assertTrue(self.model.view(205.01)["visible"])
        self.assertEqual(self.model.view(206)["seconds"], 349)
        self.model.disconnect()
        self.assertTrue(self.model.view(210)["visible"])
        self.assertEqual(self.model.view(210)["seconds"], 345)
        self.assertTrue(self.model.accept(hidden(now=1001), 211))
        self.assertFalse(self.model.view(211)["visible"])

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
        self.assertTrue(self.model.view(205.01)["visible"])
        self.assertEqual(self.model.view(205.01)["seconds"], 350)

    def test_route_clear_preserves_shared_clock_but_removes_activity(self):
        self.feed()
        offset = self.clock.offset
        self.model.clear()
        self.assertFalse(self.model.view(201)["visible"])
        self.assertEqual(self.clock.offset, offset)
        self.assertIsNone(local_deadlines({}, 201, self.clock))

    def test_verified_clock_uses_exact_evidence_delta_and_leaves_raw_fields_unchanged(self):
        for delta in (0, 1, 2.75, 300):
            with self.subTest(delta=delta):
                self.model.clear()
                base = payload()
                packet = dict(base, clock=authoritative_clock(base, delta))
                self.clock.sample(1000, 200, 200)
                self.assertTrue(self.model.accept(packet, 200))
                self.assertEqual({key: self.model.payload[key] for key in base}, base)
                self.assertEqual(local_deadlines(packet, 202, self.clock, 203), (560 - delta, 555 - delta))
                view = self.model.view(200)
                self.assertAlmostEqual(view["actual_remaining"], 360 - delta)
                self.assertEqual(view["seconds"], math.ceil(355 - delta))

    def test_verified_actual_overdue_is_separate_from_visual_zero_and_raw_overdue(self):
        clock = authoritative_clock(payload())
        for elapsed, over in ((354, False), (359, False), (359.001, True)):
            with self.subTest(elapsed=elapsed):
                view = self.feed(elapsed, clock=clock)
                self.assertEqual(view["seconds"], 0)
                self.assertEqual(view["over"], over)
                self.assertFalse(self.model.payload["over"])
                self.assertEqual(self.model.payload["phase"], "running")

    def test_same_event_upgrade_latches_across_missing_optional_fields_and_outage(self):
        self.feed()
        clock = authoritative_clock(payload())
        self.feed(1, clock=clock)
        clock["evidence"]["message_id"] = 999  # Caller mutation cannot change retained proof.
        self.assertEqual(self.model.payload["clock"]["evidence"]["message_id"], 123)
        self.feed(2)
        self.assertEqual(self.model.view(202)["actual_remaining"], 357)
        self.assertTrue(self.model.accept(hidden("unavailable", now=1003), 203))
        self.feed(4)
        self.assertEqual(self.model.view(204)["actual_remaining"], 355)
        self.assertTrue(self.model.view(209.01)["visible"])

    def test_changed_or_stale_proof_cannot_replace_clock_or_reset_deadline(self):
        good = authoritative_clock(payload())
        self.feed(5, clock=good)
        before = copy.deepcopy(self.model.payload)
        changed = copy.deepcopy(good)
        changed["evidence"]["message_id"] += 1
        for packet in (payload(6, clock=changed), payload(6, clock=authoritative_clock(payload(), 2)),
                       payload(4, clock=good), payload(6, route_key="different-route", clock=good)):
            self.assertFalse(self.model.accept(packet, 206))
            self.assertEqual(self.model.payload, before)
        self.assertTrue(self.model.view(210.01)["visible"])
        self.assertEqual(self.model.view(210.01)["seconds"], 344)

    def test_return_and_route_clear_remove_proof_and_do_not_reopen_finished_episode(self):
        self.feed(clock=authoritative_clock(payload()))
        self.assertTrue(self.model.accept(hidden("unavailable"), 201))
        self.assertTrue(self.model.accept(hidden(now=1002), 202))
        self.assertIsNone(self.model.active_payload)
        self.assertFalse(self.model.accept(payload(3, clock=authoritative_clock(payload())), 203))
        self.model.clear()
        self.feed(4)
        self.assertNotIn("clock", self.model.payload)
        self.assertEqual(self.model.view(204)["actual_remaining"], 356)

    def test_invalid_or_mismatched_evidence_never_silently_falls_back_to_raw_clock(self):
        good = dict(payload(), clock=authoritative_clock(payload()))
        mutations = (("user_id", "900002"), ("source_id", "different-source"), ("activity", "ปวดหนัก"), ("activity", []),
                     ("recorded_start", 1001), ("limit", 480), ("schema", True), ("kind", "message_date"),
                     ("started_at", float("nan")), ("deadline", 9999), ("extra", "untrusted"))
        packets = []
        for key, value in mutations:
            packet = copy.deepcopy(good)
            packet["clock"][key] = value
            packets.append(packet)
        for key, value in (("chat_id", 123), ("chat_id", True), ("message_id", 0),
                           ("message_date", 1001), ("source_id", "x" * 129), ("extra", "ignored?")):
            packet = copy.deepcopy(good)
            packet["clock"]["evidence"][key] = value
            packets.append(packet)
        packets += [dict(payload(), clock=authoritative_clock(payload(), delta)) for delta in (-1, 300.001)]
        packets.append(dict(payload(), clock=None))
        for packet in packets:
            with self.subTest(clock=packet["clock"]):
                self.assertIsNone(verified_clock(packet))
                self.assertIsNone(local_deadlines(packet, 200, self.clock))
                self.assertFalse(self.model.accept(packet, 200))

    def test_warning_payload_can_keep_legacy_actual_remaining_with_optional_clock(self):
        packet = dict(payload(265), clock=authoritative_clock(payload()))
        packet["remaining"] = packet["actual_remaining"]  # Existing break_warning contract.
        self.clock.sample(1265, 465, 465)
        self.assertEqual(local_deadlines(packet, 465, self.clock, 465), (559, 554))
        self.assertEqual(packet["remaining"], 95)


if __name__ == "__main__":
    unittest.main()
