"""Source-event ordering, disconnects and returned-employee reminder boundaries."""
from datetime import datetime, timezone
from email.utils import format_datetime
import json
import unittest

from pilot_timing import ActivityClock, AttendanceGate, source_timestamp
from pilot_clock import SourceClock


WALL = datetime(2026, 12, 5, 13, tzinfo=timezone.utc).timestamp()


def person(activity="ปวดน้อย", stamp=WALL, **extra):
    return {"match": "ok", "username": "EMPLOYEE", "activity": activity,
            "since": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "duration": 0, "status_source": "legacy_readonly", "source_mode": "live", **extra}


def alert(generation=0, deadline=WALL + 600, **extra):
    return {"alert_id": f"EMPLOYEE|2026-12-05|night|1|{generation}", "round": 1,
            "timeout": 600, "deadline": deadline, "remaining": 600,
            "away": False, "waiting_for_return": False, "reminder": False, **extra}


class ActivityClockTests(unittest.TestCase):
    def setUp(self):
        self.clock = ActivityClock()

    def test_delay_is_removed_and_margin_changes_display_only(self):
        self.assertTrue(self.clock.accept(person(), 100, WALL + 3))
        view = self.clock.view(100)
        self.assertEqual(view["remaining"], 352)
        self.assertEqual(view["real_remaining"], 357)
        self.assertEqual(view["elapsed"], 3)
        self.assertEqual(view["limit"], 360)

    def test_repeated_observations_do_not_reset_or_jump_clock(self):
        self.clock.accept(person(), 100, WALL)
        self.clock.accept(person(duration=1), 200, WALL + 999)
        self.assertEqual(self.clock.view(201)["remaining"], 254)

    def test_missing_and_disconnect_preserve_running_timer(self):
        self.clock.accept(person(), 100, WALL)
        self.clock.accept({"match": "none"}, 150, WALL + 50)
        self.clock.accept({}, 200, WALL + 100)
        self.clock.set_connected(False)
        view = self.clock.view(250)
        self.assertTrue(view["active"])
        self.assertFalse(view["connected"])
        self.assertEqual(view["remaining"], 205)

    def test_only_newer_explicit_return_clears(self):
        self.clock.accept(person(), 100, WALL)
        self.assertFalse(self.clock.accept(person("กลับที่นั่ง", WALL - 1), 110, WALL + 10))
        self.assertFalse(self.clock.accept(person("กลับที่นั่ง", WALL), 110, WALL + 10))
        self.assertTrue(self.clock.view(110)["active"])
        self.assertTrue(self.clock.accept(person("กลับที่นั่ง", WALL + 9), 110, WALL + 10))
        self.assertFalse(self.clock.view(110)["active"])
        self.assertFalse(self.clock.accept(person(), 112, WALL + 12))

    def test_newer_activity_replaces_event_but_not_with_older_timestamp(self):
        self.clock.accept(person(), 100, WALL)
        self.assertTrue(self.clock.accept(person("กินข้าว", WALL + 20), 121, WALL + 21))
        self.assertEqual(self.clock.view(121)["remaining"], 1794)
        self.assertFalse(self.clock.accept(person("ปวดหนัก", WALL + 10), 122, WALL + 22))
        self.assertEqual(self.clock.view(122)["activity"], "กินข้าว")

    def test_source_identity_snapshot_and_future_errors_do_not_destroy_event(self):
        self.clock.accept(person(user_id="12"), 100, WALL)
        for info in (person(user_id="13", stamp=WALL + 1),
                     person(username="OTHER", stamp=WALL + 1, user_id="12"),
                     person(stamp=WALL + 1, status_source="temporary", user_id="12"),
                     person(stamp=WALL + 1, snapshot_mode=True, user_id="12"),
                     person(stamp=WALL + 50, user_id="12")):
            self.assertFalse(self.clock.accept(info, 101, WALL + 1))
        self.assertTrue(self.clock.view(101)["active"])

    def test_warn_exactly_at_90_display_seconds_once_then_actual_overdue(self):
        self.clock.accept(person(), 100, WALL)
        self.assertIsNone(self.clock.warning_due(364.999))
        warning = self.clock.warning_due(365)
        self.assertEqual(warning["remaining"], 90)
        self.assertEqual(warning["actual_remaining"], 95)
        self.assertFalse(warning["over"])
        self.assertIsNone(self.clock.warning_due(366))
        self.assertFalse(self.clock.view(456)["over"])
        self.assertEqual(self.clock.view(456)["remaining"], -1)
        self.assertIsNone(self.clock.warning_due(460))
        self.assertTrue(self.clock.warning_due(460.001)["over"])
        self.assertIsNone(self.clock.warning_due(500))

    def test_starting_already_overdue_gives_only_one_overdue_alert(self):
        self.clock.accept(person(), 100, WALL + 500)
        self.assertTrue(self.clock.warning_due(100)["over"])
        self.assertIsNone(self.clock.warning_due(101))
        self.assertTrue(self.clock.view(9999)["active"])

    def test_reload_keeps_source_deadline_and_warning_acknowledgment(self):
        self.clock.accept(person(), 100, WALL)
        self.clock.warning_due(365)
        stored = json.loads(json.dumps(self.clock.dump()))
        restored = ActivityClock()
        self.assertTrue(restored.load(stored, 20, WALL + 280))
        self.assertEqual(restored.view(20)["remaining"], 75)
        self.assertIsNone(restored.warning_due(20))

    def test_reload_return_keeps_watermark_against_old_away_snapshot(self):
        self.clock.accept(person("กลับที่นั่ง", WALL + 10), 110, WALL + 10)
        restored = ActivityClock()
        self.assertTrue(restored.load(self.clock.dump(), 20, WALL + 30))
        self.assertFalse(restored.accept(person(), 21, WALL + 31))
        self.assertFalse(restored.view(21)["active"])

    def test_incomplete_time_is_not_synthesized(self):
        for value in (None, "20:33", "2026-12-05T20:33:00", "bad", float("nan")):
            self.assertIsNone(source_timestamp(value))
        self.assertEqual(source_timestamp("2026-12-05T20:00:00+07:00"), WALL)
        self.assertEqual(source_timestamp("2026-12-05T13:00:00Z"), WALL)

    def test_case_only_return_is_same_person_but_uid_and_time_guards_stay_strict(self):
        old_name, new_name = "ODOL-MUNICH-IOS123", "ODOL-MUNICH-iOS123"
        self.clock.accept(person(username=old_name, user_id="12"), 100, WALL)
        for info in (
                person("กลับที่นั่ง", WALL + 1, username=new_name, user_id="13"),
                person("กลับที่นั่ง", WALL + 1, username=new_name),
                person("กลับที่นั่ง", WALL - 1, username=new_name, user_id="12"),
                person("กลับที่นั่ง", WALL + 10, username=new_name, user_id="12"),
                person("กลับที่นั่ง", WALL + 1, username="MUNICH", user_id="12"),
                person("กลับที่นั่ง", WALL + 1, username="ODOL-MUNICH-EE89", user_id="12")):
            self.assertFalse(self.clock.accept(info, 101, WALL + 1))
            self.assertTrue(self.clock.view(101)["active"])
        self.assertTrue(self.clock.accept(
            person("กลับที่นั่ง", WALL + 1, username=new_name, user_id="12"), 101, WALL + 1))
        self.assertFalse(self.clock.view(101)["active"])
        self.assertEqual(self.clock.user_id, "12")
        self.assertEqual(self.clock.username, new_name)

    def test_case_only_duplicate_retains_original_event_id_deadline_and_warning_state(self):
        self.clock.accept(person(username="ODOL-MUNICH-IOS123", user_id="12"), 100, WALL)
        self.clock.warning_due(365)
        original = dict(self.clock.event)
        self.assertTrue(self.clock.accept(
            person(username="ODOL-MUNICH-iOS123", user_id="12"), 366, WALL + 266))
        self.assertEqual(self.clock.event, original)
        self.assertEqual(self.clock.warned, {"near"})
        self.assertIsNone(self.clock.warning_due(367))
        # A genuinely newer event adopts the source spelling and its own clock.
        self.assertTrue(self.clock.accept(
            person("กินข้าว", WALL + 267, username="ODOL-MUNICH-iOS123", user_id="12"),
            367, WALL + 267))
        self.assertNotEqual(self.clock.event["event_id"], original["event_id"])


class AttendanceGateTests(unittest.TestCase):
    def test_measured_date_uncertainty_handles_asymmetric_latency_for_all_rounds(self):
        for rnd in (1, 2, 3):
            for generation in (0, 1):
                with self.subTest(round=rnd, generation=generation):
                    # Date is generated at WALL+.9 and its response takes2.8s.
                    # A valid calibrated estimate is therefore1.8s behind.
                    clock = SourceClock(wall=lambda: WALL + .9, monotonic=lambda: 100)
                    header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
                    self.assertTrue(clock.accept_date(header, 100, 102.8))
                    self.assertAlmostEqual(clock.uncertainty, 1.9)
                    received = 102.8
                    packet = alert(generation, WALL + 603.7, round=rnd,
                                   alert_id=f"EMPLOYEE|2026-12-05|night|{rnd}|{generation}")
                    original = dict(packet)
                    self.assertGreater(packet["deadline"] - clock.now(received), 601)
                    gate = AttendanceGate()
                    popup = gate.accept(packet, received, clock.now(received),
                                        clock_uncertainty=clock.uncertainty)
                    self.assertEqual(popup["remaining"], 600)
                    self.assertFalse(popup["reminder"])
                    self.assertEqual(gate.alert, original)
                    self.assertEqual(packet, original)
                    anchored = received + 600
                    self.assertEqual(gate.monotonic_deadline, anchored)
                    # Duplicate and conflicting packets cannot reset or extend it,
                    # even if a subsequent local sample has greater uncertainty.
                    self.assertIsNone(gate.accept(packet, received + 100, clock.now(received + 100),
                                                  clock_uncertainty=2))
                    self.assertIsNone(gate.accept({**packet, "deadline": packet["deadline"] + 1},
                                                  received + 101, clock.now(received + 101),
                                                  clock_uncertainty=2))
                    self.assertEqual(gate.monotonic_deadline, anchored)
                    self.assertIsNone(gate.tick(received + 419.999))
                    popup = gate.tick(received + 420)
                    self.assertTrue(popup["reminder"])
                    self.assertEqual(popup["remaining"], 180)
                    self.assertIsNone(gate.tick(anchored))

    def test_clock_uncertainty_is_local_bounded_and_invalid_values_do_not_relax_guard(self):
        for invalid in (None, True, False, "2", -1, float("nan"), float("inf")):
            with self.subTest(uncertainty=invalid):
                gate = AttendanceGate()
                self.assertIsNone(gate.accept(alert(deadline=WALL + 601.01), 100, WALL,
                                              clock_uncertainty=invalid))
                self.assertIsNone(gate.alert)
                self.assertEqual(gate.accept(alert(deadline=WALL + 601), 100, WALL,
                                             clock_uncertainty=invalid)["remaining"], 600)
        for measured in (1.5, 2, 10000):
            with self.subTest(measured=measured):
                gate = AttendanceGate()
                bound = min(2, measured)
                self.assertEqual(gate.accept(alert(deadline=WALL + 600 + bound), 100, WALL,
                                             clock_uncertainty=measured)["remaining"], 600)
                rejected = AttendanceGate()
                self.assertIsNone(rejected.accept(alert(deadline=WALL + 600 + bound + .01),
                                                  100, WALL, clock_uncertainty=measured))
                self.assertIsNone(rejected.alert)
        # Server payload fields cannot opt themselves into a wider tolerance.
        injected = AttendanceGate()
        self.assertIsNone(injected.accept(alert(deadline=WALL + 601.5, clock_uncertainty=2,
                                               remaining=600), 100, WALL))
        self.assertIsNone(injected.alert)

    def test_measured_uncertainty_reload_does_not_replay_completed_or_expired_window(self):
        gate = AttendanceGate()
        packet = alert(1, WALL + 601.8)
        self.assertEqual(gate.accept(packet, 100, WALL, clock_uncertainty=1.9)["remaining"], 600)
        stored = json.loads(json.dumps(gate.dump()))
        restored = AttendanceGate()
        self.assertTrue(restored.load(stored, 10, WALL, clock_uncertainty=1.9))
        self.assertEqual(restored.alert["deadline"], packet["deadline"])
        self.assertEqual(restored.monotonic_deadline, 610)
        self.assertIsNone(restored.tick(429.999))
        self.assertEqual(restored.tick(430)["remaining"], 180)
        expired = AttendanceGate()
        self.assertTrue(expired.load(stored, 10, WALL + 700, clock_uncertainty=2))
        self.assertIsNone(expired.tick(10))
        self.assertLess(expired.monotonic_deadline, 10)
        gate.complete(1)
        completed = AttendanceGate()
        self.assertTrue(completed.load(gate.dump(), 10, WALL, clock_uncertainty=1.9))
        self.assertIsNone(completed.monotonic_deadline)
        self.assertIsNone(completed.accept(alert(2, WALL + 601.8), 10, WALL,
                                           clock_uncertainty=1.9))

    def test_http_date_quantization_does_not_suppress_initial_or_delay_return_reminder(self):
        for rnd in (1, 2, 3):
            for generation in (0, 1):
                with self.subTest(round=rnd, generation=generation):
                    clock = SourceClock(wall=lambda: WALL, monotonic=lambda: 100.0)
                    header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
                    self.assertTrue(clock.accept_date(header, 100.0, 100.02))
                    self.assertAlmostEqual(clock.uncertainty, .51)
                    received = 100.03
                    packet = alert(generation, WALL + .93 + 600, round=rnd,
                                   alert_id=f"EMPLOYEE|2026-12-05|night|{rnd}|{generation}")
                    original_packet = dict(packet)
                    self.assertGreater(packet["deadline"] - clock.now(received), 600.001)
                    gate = AttendanceGate()
                    popup = gate.accept(packet, received, clock.now(received))
                    self.assertEqual(popup["remaining"], 600)
                    self.assertFalse(popup["reminder"])
                    self.assertEqual(packet, original_packet)
                    self.assertEqual(gate.alert, original_packet)
                    anchored = received + 600
                    self.assertEqual(gate.monotonic_deadline, anchored)
                    self.assertIsNone(gate.accept(packet, received + 100, clock.now(received + 100)))
                    self.assertEqual(gate.monotonic_deadline, anchored)
                    self.assertIsNone(gate.tick(received + 419.99))
                    reminder = gate.tick(received + 420)
                    self.assertTrue(reminder["reminder"])
                    self.assertEqual(reminder["remaining"], 180)
                    self.assertIsNone(gate.tick(anchored))

    def test_deadline_tolerance_stays_bounded_and_expired_saved_remaining_cannot_restart(self):
        accepted = AttendanceGate()
        packet = alert(deadline=WALL + 601)
        self.assertEqual(accepted.accept(packet, 100, WALL)["remaining"], 600)
        self.assertEqual(accepted.alert["deadline"], WALL + 601)
        self.assertEqual(accepted.monotonic_deadline, 700)
        rejected = AttendanceGate()
        self.assertIsNone(rejected.accept(alert(deadline=WALL + 601.001), 100, WALL))
        self.assertIsNone(rejected.alert)
        expired = AttendanceGate()
        self.assertIsNone(expired.accept(alert(deadline=WALL - 1, remaining=600), 100, WALL))
        self.assertIsNone(expired.tick(101))
        restored = AttendanceGate()
        self.assertTrue(restored.load(expired.dump(), 200, WALL + 100))
        self.assertIsNone(restored.tick(200))
        self.assertLess(restored.monotonic_deadline, 200)

    def test_at_seat_initial_and_seven_minute_reminder(self):
        gate = AttendanceGate()
        first = gate.accept(alert(), 100, WALL)
        self.assertFalse(first["reminder"])
        self.assertEqual(first["remaining"], 600)
        self.assertIsNone(gate.tick(519.999))
        self.assertEqual(gate.tick(520)["remaining"], 180)
        self.assertIsNone(gate.tick(521))

    def test_wait_is_silent_then_return_pops_and_reminds_after_seven_minutes(self):
        gate = AttendanceGate()
        waiting = alert(deadline=None, waiting_for_return=True, away=True)
        self.assertIsNone(gate.accept(waiting, 100, WALL))
        self.assertIsNone(gate.tick(800))
        returned = alert(1, WALL + 1500)
        initial = gate.accept(returned, 1000, WALL + 900)
        self.assertFalse(initial["reminder"])
        self.assertEqual(initial["remaining"], 600)
        self.assertIsNone(gate.tick(1419.999))
        popup = gate.tick(1420)
        self.assertTrue(popup["reminder"])
        self.assertEqual(popup["remaining"], 180)

    def test_return_popup_is_once_across_replays_and_restart(self):
        gate = AttendanceGate()
        self.assertFalse(gate.accept(alert(1), 100, WALL)["reminder"])
        self.assertIsNone(gate.accept(alert(1), 110, WALL + 10))
        restored = AttendanceGate()
        self.assertTrue(restored.load(json.loads(json.dumps(gate.dump())), 20, WALL + 30))
        self.assertTrue(restored.initial_shown)
        self.assertIsNone(restored.accept(alert(1), 21, WALL + 31))
        self.assertIsNone(restored.tick(409.999))
        self.assertTrue(restored.tick(410)["reminder"])
        self.assertIsNone(restored.accept(alert(1, reminder=True), 411, WALL + 421))

    def test_duplicate_or_conflicting_deadline_cannot_extend_window(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        self.assertIsNone(gate.accept(alert(1), 200, WALL + 999))
        self.assertIsNone(gate.accept(alert(1, WALL + 650), 201, WALL + 101))
        self.assertEqual(gate.tick(520)["remaining"], 180)
        self.assertIsNone(gate.accept(alert(1, reminder=True), 521, WALL + 421))

    def test_completed_cycle_never_replays_after_late_red_or_return_generation(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        self.assertTrue(gate.complete(1))
        self.assertIsNone(gate.tick(520))
        self.assertIsNone(gate.accept(alert(2), 101, WALL + 1))

    def test_wrong_round_completion_does_not_cancel_reminder(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        self.assertFalse(gate.complete(2))
        self.assertIsNotNone(gate.tick(520))

    def test_old_generation_and_old_cycle_cannot_replace_new_window(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        self.assertIsNone(gate.accept(alert(0), 101, WALL + 1))
        self.assertIsNone(gate.accept(alert(1, alert_id="EMPLOYEE|2026-12-04|night|1|1"), 102, WALL + 2))
        self.assertEqual(gate.alert["alert_id"], alert(1)["alert_id"])

    def test_expired_or_malformed_alert_never_replays(self):
        gate = AttendanceGate()
        for item in (alert(deadline=float("nan")), alert(deadline=WALL + 2000),
                     alert(round=2), alert(timeout=300), alert(alert_id="bad")):
            self.assertIsNone(gate.accept(item, 100, WALL))
        self.assertIsNone(gate.accept(alert(deadline=WALL - 1), 100, WALL))
        self.assertIsNone(gate.tick(101))

    def test_away_suppresses_alert_without_restarting_server_deadline(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        gate.set_away(True)
        self.assertIsNone(gate.tick(520))
        gate.set_away(False)
        self.assertEqual(gate.tick(530)["remaining"], 170)

    def test_reload_preserves_return_deadline_and_shown_reminder(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        gate.tick(520)
        restored = AttendanceGate()
        self.assertTrue(restored.load(json.loads(json.dumps(gate.dump())), 20, WALL + 450))
        self.assertIsNone(restored.tick(21))
        self.assertEqual(restored.monotonic_deadline, 170)

    def test_reload_completed_window_stays_complete(self):
        gate = AttendanceGate()
        gate.accept(alert(1), 100, WALL)
        gate.complete(1)
        restored = AttendanceGate()
        self.assertTrue(restored.load(gate.dump(), 20, WALL + 450))
        self.assertIsNone(restored.tick(21))
        self.assertIsNone(restored.accept(alert(1), 22, WALL + 452))


if __name__ == "__main__":
    unittest.main()
