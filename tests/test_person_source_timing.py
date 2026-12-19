"""A manually selected Telegram identity owns its clocks and its quota."""
from datetime import datetime, timezone
import json
import unittest

from pilot_timing import ActivityClock, AttendanceGate


WALL = datetime(2026, 12, 9, 4, tzinfo=timezone.utc).timestamp()


def bound(activity="ปวดน้อย", stamp=WALL, **extra):
    return {"match": "ok", "status_source": "admin_telegram", "source_mode": "live",
            "source_revision": "binding-one", "user_id": "1234567890",
            "username": "TEST-ALPHA-SITE", "activity": activity,
            "since": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "activity_limit_seconds": 480, **extra}


def post_alert(post, number, deadline, generation=0, identity="1234567890:binding-one"):
    """Bell gives every test-group post its own identity: '<uid>:<rev>@<12-digit post>'."""
    return {"alert_id": "%s@%012d|2026-12-09|day|%d|%d" % (identity, post, number, generation),
            "round": number, "timeout": 600, "deadline": deadline, "away": False,
            "waiting_for_return": False}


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
                                           username="TEST-ALPHA-SITE 08.00-20.00"), 102, WALL + 2))
        self.assertFalse(clock.view(102)["active"])

    def test_revision_changes_only_through_explicit_status_selection(self):
        clock = ActivityClock()
        clock.accept(bound(), 100, WALL)
        self.assertFalse(clock.accept(bound(source_revision="binding-two"), 110, WALL + 10))
        self.assertFalse(clock.select_source({"match": "none"}))
        self.assertTrue(clock.view(110)["active"])
        self.assertTrue(clock.select_source(bound(match="source_unavailable", source_revision="binding-two")))
        self.assertFalse(clock.view(110)["active"])
        self.assertEqual(clock.scope, ("admin_telegram", "binding-two", "1234567890"))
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
        packet = {"alert_id": "binding-one:1234567890|2026-12-09|middle|2|1", "round": 2,
                  "timeout": 600, "deadline": WALL + 600, "away": False,
                  "waiting_for_return": False}
        initial = gate.accept(packet, 100, WALL)
        self.assertFalse(initial["reminder"])
        self.assertEqual(initial["remaining"], 600)
        self.assertIsNone(gate.tick(519.999))
        self.assertEqual(gate.tick(520)["remaining"], 180)



class TestGroupPostTests(unittest.TestCase):
    """A test group pops for every new post: each post is a round of its own."""

    def test_each_post_pops_after_a_check_and_in_any_round_order(self):
        gate = AttendanceGate()
        self.assertEqual(gate.accept(post_alert(200, 2, WALL + 600), 100, WALL)["round"], 2)
        self.assertTrue(gate.complete(2))
        self.assertEqual(gate.accept(post_alert(201, 2, WALL + 660), 160, WALL + 60)["round"], 2)
        self.assertEqual(gate.accept(post_alert(202, 1, WALL + 720), 220, WALL + 120)["round"], 1)
        # An older post never comes back; the newest keeps the once-only rules.
        self.assertIsNone(gate.accept(post_alert(201, 2, WALL + 660), 221, WALL + 121))
        self.assertIsNone(gate.accept(post_alert(202, 1, WALL + 720), 222, WALL + 122))
        self.assertEqual(gate.tick(640)["remaining"], 180)
        self.assertTrue(gate.complete(1))
        self.assertIsNone(gate.accept(post_alert(202, 1, WALL + 720), 223, WALL + 123))
        restored = AttendanceGate()
        self.assertTrue(restored.load(json.loads(json.dumps(gate.dump())), 300, WALL + 200))
        self.assertIsNone(restored.accept(post_alert(202, 1, WALL + 720), 301, WALL + 201))
        self.assertEqual(restored.accept(post_alert(203, 3, WALL + 800), 302, WALL + 202)["round"], 3)

    def test_only_a_bound_identity_with_a_twelve_digit_post_counts_as_a_post(self):
        gate = AttendanceGate()
        gate.accept(post_alert(200, 1, WALL + 600), 100, WALL)
        gate.complete(1)
        for identity in ("1234567890:binding-one@200", "1234567890:binding-one@0000000002010",
                         "1234567890:binding-one@00000000020x", "1234567890:binding-one@000000000000",
                         "NAME@000000000201", "1234567890:binding-two@000000000201"):
            with self.subTest(identity=identity):
                packet = {**post_alert(1, 1, WALL + 601), "alert_id": identity + "|2026-12-09|day|1|0"}
                self.assertIsNone(gate.accept(packet, 101, WALL + 1))

    def test_a_binding_can_move_between_test_posts_and_ordinary_rounds(self):
        gate = AttendanceGate()
        plain = {"alert_id": "1234567890:binding-one|2026-12-09|day|2|0", "round": 2, "timeout": 600,
                 "deadline": WALL + 600, "away": False, "waiting_for_return": False}
        self.assertEqual(gate.accept(plain, 100, WALL)["round"], 2)
        self.assertEqual(gate.accept(post_alert(201, 1, WALL + 660), 160, WALL + 60)["round"], 1)
        later = {**plain, "alert_id": "1234567890:binding-one|2026-12-09|day|3|0", "round": 3,
                 "deadline": WALL + 720}
        self.assertEqual(gate.accept(later, 220, WALL + 120)["round"], 3)
        self.assertIsNone(gate.accept(plain, 221, WALL + 121))  # ordinary rounds keep their order

    def test_a_status_naming_a_newer_post_ends_the_pending_post(self):
        # The tester posts again and checks the new post before Bell alerts it:
        # the status names the newer post, so the old popup must not linger.
        gate = AttendanceGate()
        self.assertEqual(gate.accept(post_alert(200, 1, WALL + 600), 100, WALL)["round"], 1)
        for cycle in ("2026-12-09T01:05:00+00:00#200", "2026-12-09T01:05:00+00:00#199",
                      "2026-12-09T01:05:00+00:00", "2026-12-09T01:05:00+00:00#0201",
                      "2026-12-09T01:05:00+00:00#2x", "#201", None, 201):
            with self.subTest(cycle=cycle):
                self.assertFalse(gate.supersede(cycle))
        self.assertTrue(gate.supersede("2026-12-09T01:05:00+00:00#201"))
        self.assertIsNone(gate.tick(530))  # no reminder for a post that is over
        self.assertFalse(gate.supersede("2026-12-09T01:05:00+00:00#202"))
        self.assertIsNone(gate.accept(post_alert(200, 1, WALL + 600), 101, WALL + 1))
        self.assertEqual(gate.accept(post_alert(201, 2, WALL + 660), 160, WALL + 60)["round"], 2)

    def test_a_popup_for_an_older_post_is_outdated(self):
        gate = AttendanceGate()
        shown = gate.accept(post_alert(200, 1, WALL + 600), 100, WALL)
        self.assertFalse(gate.outdated(shown))
        self.assertFalse(gate.outdated(shown, "2026-12-09T01:05:00+00:00#200"))
        self.assertTrue(gate.outdated(shown, "2026-12-09T01:05:00+00:00#201"))
        # Returning to the next post opens its popup and retires the old popup.
        self.assertIsNotNone(gate.accept(post_alert(201, 1, WALL + 660, generation=1), 160, WALL + 60))
        self.assertTrue(gate.outdated(shown))
        plain = {"alert_id": "1234567890:binding-one|2026-12-09|day|2|0", "round": 2, "timeout": 600,
                 "deadline": WALL + 700, "away": False, "waiting_for_return": False}
        for other in (plain, post_alert(150, 1, WALL + 600, identity="1234567890:binding-two"), None, {}):
            with self.subTest(other=other):
                self.assertFalse(gate.outdated(other, "2026-12-09T01:05:00+00:00#999"))
        self.assertFalse(AttendanceGate().outdated(shown, "2026-12-09T01:05:00+00:00#999"))

    def test_an_ordinary_round_is_never_superseded(self):
        plain = {"alert_id": "1234567890:binding-one|2026-12-09|day|2|0", "round": 2, "timeout": 600,
                 "deadline": WALL + 600, "away": False, "waiting_for_return": False}
        gate = AttendanceGate()
        self.assertFalse(gate.supersede("2026-12-09T01:05:00+00:00#201"))  # no alert at all
        gate.accept(plain, 100, WALL)
        self.assertFalse(gate.supersede("2026-12-09T01:05:00+00:00#201"))
        self.assertEqual(gate.tick(530)["remaining"], 170)

    def test_completed_posts_keep_the_newest_thirty_two(self):
        gate = AttendanceGate()
        for post in range(95, 135):  # Zero padding keeps 99 before 100 when trimming.
            self.assertIsNotNone(gate.accept(post_alert(post, 1, WALL + 600 + post), post, WALL + post))
            self.assertTrue(gate.complete(1))
        key = "1234567890:binding-one@%012d|2026-12-09|day|1"
        self.assertEqual(len(gate.completed), 32)
        self.assertEqual({key % 103, key % 134} - gate.completed, set())
        self.assertEqual({key % 95, key % 102} & gate.completed, set())

if __name__ == "__main__":
    unittest.main()
