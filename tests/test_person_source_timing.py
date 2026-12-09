"""A manually selected Telegram identity owns its clocks and its quota."""
from datetime import datetime, timezone
import json
import unittest

from pilot_timing import ActivityClock, AttendanceGate


WALL = datetime(2026, 12, 9, 4, tzinfo=timezone.utc).timestamp()


def bound(activity="ปวดน้อย", stamp=WALL, **extra):
    return {"match": "ok", "status_source": "admin_telegram", "source_mode": "live",
            "source_revision": "binding-one", "user_id": "7437856233",
            "username": "FT-GOYA-TT-789BET", "activity": activity,
            "since": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "activity_limit_seconds": 480, **extra}


class BoundActivityTests(unittest.TestCase):
    def test_group_eight_minute_quota_uses_original_second_and_display_margin_only(self):
        clock = ActivityClock()
        self.assertTrue(clock.accept(bound(), 100, WALL + 3))
        view = clock.view(100)
        self.assertEqual((view["limit"], view["remaining"], view["real_remaining"]), (480, 472, 477))
        self.assertIsNone(clock.warning_due(481.999))
        warning = clock.warning_due(482)
        self.assertEqual((warning["remaining"], warning["actual_remaining"]), (90, 95))
        self.assertFalse(clock.view(575)["over"])
        self.assertTrue(clock.view(577.001)["over"])

    def test_absent_or_invalid_bound_quota_never_uses_original_six_minutes(self):
        for quota in (None, True, 0, -1, "480", 480.0, 86401):
            with self.subTest(quota=quota):
                clock = ActivityClock()
                self.assertFalse(clock.accept(bound(activity_limit_seconds=quota), 100, WALL))
                self.assertFalse(clock.view(100)["active"])

    def test_missing_feed_duplicate_and_changed_quota_do_not_restart_or_end_activity(self):
        clock = ActivityClock()
        clock.accept(bound(), 100, WALL)
        clock.warning_due(485)
        original = dict(clock.event)
        for packet in (bound(match="source_unavailable"), {},
                       bound(activity_limit_seconds=360), bound(stamp=WALL - 1)):
            self.assertFalse(clock.accept(packet, 490, WALL + 390))
        self.assertTrue(clock.accept(bound(), 491, WALL + 391))
        self.assertEqual(clock.event, original)
        self.assertIsNone(clock.warning_due(491))

    def test_exact_uid_allows_source_name_change_but_wrong_identity_never_clears(self):
        clock = ActivityClock()
        clock.accept(bound(), 100, WALL)
        for packet in (bound("กลับที่นั่ง", WALL + 2, user_id="7437856234"),
                       bound("กลับที่นั่ง", WALL + 2, source_revision="binding-two"),
                       bound("กลับที่นั่ง", WALL + 2, status_source="other")):
            self.assertFalse(clock.accept(packet, 102, WALL + 2))
            self.assertTrue(clock.view(102)["active"])
        self.assertTrue(clock.accept(bound("กลับที่นั่ง", WALL + 2,
                                           username="FT-GOYA-TT-789BET 08.00-20.00"), 102, WALL + 2))
        self.assertFalse(clock.view(102)["active"])

    def test_revision_changes_only_through_explicit_status_selection(self):
        clock = ActivityClock()
        clock.accept(bound(), 100, WALL)
        self.assertFalse(clock.accept(bound(source_revision="binding-two"), 110, WALL + 10))
        self.assertFalse(clock.select_source({"match": "none"}))
        self.assertTrue(clock.view(110)["active"])
        self.assertTrue(clock.select_source(bound(match="source_unavailable", source_revision="binding-two")))
        self.assertFalse(clock.view(110)["active"])
        self.assertEqual(clock.scope, ("admin_telegram", "binding-two", "7437856233"))
        self.assertTrue(clock.select_source({"match": "none", "status_source": "legacy_readonly",
                                             "source_revision": None}))
        self.assertEqual(clock.scope, ("legacy_readonly", None, None))

    def test_restart_preserves_bound_quota_deadline_uid_and_warning_ack(self):
        clock = ActivityClock()
        clock.accept(bound(), 100, WALL)
        clock.warning_due(485)
        restored = ActivityClock()
        self.assertTrue(restored.load(json.loads(json.dumps(clock.dump())), 20, WALL + 400))
        self.assertEqual(restored.scope, clock.scope)
        self.assertEqual((restored.view(20)["limit"], restored.view(20)["remaining"]), (480, 75))
        self.assertIsNone(restored.warning_due(20))
        self.assertFalse(restored.accept({**bound("กลับที่นั่ง", WALL + 401),
                                         "status_source": "legacy_readonly", "source_revision": None},
                                        21, WALL + 401))

    def test_restart_after_return_retains_binding_without_inventing_activity(self):
        clock = ActivityClock()
        clock.accept(bound("กลับที่นั่ง"), 100, WALL)
        restored = ActivityClock()
        self.assertTrue(restored.load(clock.dump(), 20, WALL + 30))
        self.assertEqual(restored.scope, clock.scope)
        self.assertFalse(restored.view(20)["active"])
        self.assertFalse(restored.accept(bound(stamp=WALL - 1), 21, WALL + 31))

    def test_old_schema_original_timer_still_restores_original_quota(self):
        old = {"schema": 1, "username": "ORIGINAL", "user_id": None, "watermark": WALL,
               "warned": [], "event": {"username": "ORIGINAL", "user_id": None,
               "activity": "ปวดน้อย", "since": datetime.fromtimestamp(WALL, timezone.utc).isoformat()}}
        clock = ActivityClock()
        self.assertTrue(clock.load(old, 100, WALL + 10))
        self.assertEqual(clock.scope, ("legacy_readonly", None, None))
        self.assertEqual((clock.view(100)["limit"], clock.view(100)["remaining"]), (360, 345))

    def test_middle_shift_return_keeps_600_seconds_and_420_second_reminder(self):
        gate = AttendanceGate()
        packet = {"alert_id": "binding-one:7437856233|2026-12-09|middle|2|1", "round": 2,
                  "timeout": 600, "deadline": WALL + 600, "away": False,
                  "waiting_for_return": False}
        self.assertIsNone(gate.accept(packet, 100, WALL))
        self.assertIsNone(gate.tick(519.999))
        self.assertEqual(gate.tick(520)["remaining"], 180)


if __name__ == "__main__":
    unittest.main()
