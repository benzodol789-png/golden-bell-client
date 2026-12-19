"""Exercise real pilot event helpers without launching Tk, sockets, audio or HTTP."""
import ast
import copy
import io
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pilot_clock import SourceClock
from pilot_timing import ActivityClock, AttendanceGate, source_timestamp


WALL = datetime(2026, 12, 5, 13, tzinfo=timezone.utc).timestamp()
SOURCE = Path(__file__).resolve().parents[1] / "student.py"
HELPERS = {"pilot_save", "pilot_identity", "pilot_confirm_checkin", "pilot_member_status",
           "pilot_complete_checkin", "pilot_update_activity", "pilot_resume_checkin", "pilot_apply_checkin_alert",
           "pilot_checkin_alert", "pilot_tick", "on_checkin_alert", "on_checkin_alert_clear",
           "on_break_warning", "on_break_warning_clear", "on_members_status", "disconnect",
           "enter_room_on_double_click", "clean_name", "entry_name"}


def person(activity="ปวดน้อย", elapsed=0, rounds=None):
    return {"match": "ok", "username": "EMPLOYEE", "activity": activity,
            "since": datetime.fromtimestamp(WALL + elapsed, timezone.utc).isoformat(),
            "rounds": rounds or ["red", "gray", "gray"], "duration": 0,
            "status_source": "legacy_readonly", "source_mode": "live"}


def alert(generation=0, deadline=WALL + 600, **extra):
    return {"alert_id": f"EMPLOYEE|2026-12-05|night|1|{generation}", "round": 1,
            "timeout": 600, "deadline": deadline, "remaining": 600,
            "away": False, "waiting_for_return": False, "reminder": False, **extra}


class FakeTime:
    def __init__(self):
        self.value = 100.0

    def monotonic(self):
        return self.value

    def time(self):
        return WALL + self.value - 100


class MemoryPrefs:
    def __init__(self):
        self.data = {}
        self.writes = []

    def get(self, key, default=None):
        return copy.deepcopy(self.data.get(key, default))

    def set(self, key, value):
        self.writes.append((key, copy.deepcopy(value)))
        self.data[key] = copy.deepcopy(value)


class PilotIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in HELPERS]
        if {node.name for node in nodes} != HELPERS:
            raise AssertionError("Pilot helpers missing")
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec")

    def setUp(self):
        self.time = FakeTime()
        self.prefs = MemoryPrefs()
        self.queue, self.scheduled = [], []
        root = Mock()
        root.after.side_effect = self.schedule
        self.ns = {
            "root": root, "time": self.time, "prefs": self.prefs,
            "source_timestamp": source_timestamp,
            "state": {"name": "EMPLOYEE", "room": "Room A", "connected": True, "watchdog": True},
            "name_entry": Mock(), "pilot_clock": SourceClock(self.time.time, self.time.monotonic),
            "pilot_activity": ActivityClock(), "pilot_attendance": AttendanceGate(),
            "pilot_state": {"name": None, "saved": None, "last_status": 0.0, "info": {}, "timer": None},
            "checkin_state": {"alert": None}, "break_state": {"acked": None},
            "close_break_popup": Mock(), "close_checkin_popup": Mock(),
            "show_break_popup": Mock(), "show_checkin_popup": Mock(),
            "status_info": {"people": {}, "round": 1}, "member_tree": Mock(),
            "render_members": Mock(), "render_my_checkin": Mock(), "conn_label": Mock(),
            "update_tray": Mock(), "room_tree": Mock(), "join_selected": Mock(),
            "pilot_lobby_poll": Mock(),
        }
        self.ns["name_entry"].get.return_value = "EMPLOYEE"
        self.ns["show_checkin_popup"].side_effect = lambda data: self.ns["checkin_state"].update(alert=data)
        self.ns["close_checkin_popup"].side_effect = self.close_checkin
        exec(self.code, self.ns)
        self.call("pilot_identity")
        self.ns["close_break_popup"].reset_mock()
        self.ns["close_checkin_popup"].reset_mock()

    def close_checkin(self, clear_alert=False, **unused):
        if clear_alert:
            self.ns["checkin_state"]["alert"] = None

    def schedule(self, delay, fn, *args):
        (self.queue if delay == 0 else self.scheduled).append((fn, args))
        return "timer"

    def drain(self):
        while self.queue:
            fn, args = self.queue.pop(0)
            fn(*args)

    def call(self, name, *args):
        return self.ns[name](*args)

    def member(self, info, at=None):
        if at is not None:
            self.time.value = at
        self.call("on_members_status", {"room": "Room A", "current_round": 1,
                                       "people": {} if info is None else {"EMPLOYEE": info}})
        self.drain()

    def checkin(self, data):
        self.call("on_checkin_alert", data)
        self.drain()

    def test_activity_begins_from_source_event_and_warns_at_ninety_seconds_once(self):
        self.member(person())
        self.assertTrue(self.ns["pilot_activity"].view(100)["active"])
        self.time.value = 364.999
        self.call("pilot_tick")
        self.ns["show_break_popup"].assert_not_called()
        self.time.value = 365
        self.call("pilot_tick")
        popup = self.ns["show_break_popup"].call_args.args[0]
        self.assertEqual(popup["remaining"], 90)
        self.assertFalse(popup["over"])
        self.call("on_break_warning", {"remaining": 60, "activity": "ปวดน้อย"})
        self.time.value = 395
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_break_popup"].call_count, 1)

    def test_missing_status_legacy_clear_and_disconnect_never_hide_clock(self):
        self.member(person())
        self.member(None, 130)
        self.call("on_break_warning_clear", {})
        self.call("disconnect")
        self.drain()
        self.time.value = 140
        self.call("pilot_tick")
        view = self.ns["pilot_activity"].view(140)
        self.assertTrue(view["active"])
        self.assertFalse(view["connected"])
        self.assertEqual(view["remaining"], 315)

    def test_newer_return_hides_clock_and_closes_activity_popup(self):
        self.member(person())
        self.time.value = 365
        self.call("pilot_tick")
        self.ns["close_break_popup"].reset_mock()
        self.member(person("กลับที่นั่ง", 270), 370)
        self.assertFalse(self.ns["pilot_activity"].view(370)["active"])
        self.ns["close_break_popup"].assert_called_once_with()
        self.assertIsNone(self.ns["break_state"]["acked"])

    def test_older_return_cannot_stop_clock_or_unsuppress_attendance(self):
        self.member(person())
        self.assertTrue(self.ns["pilot_attendance"].away)
        self.member(person("กลับที่นั่ง", -10), 110)
        self.assertTrue(self.ns["pilot_activity"].view(110)["active"])
        self.assertTrue(self.ns["pilot_attendance"].away)

    def test_case_only_return_and_duplicate_refresh_personal_status(self):
        self.member(person())
        returned = {**person("กลับที่นั่ง", 20), "username": "employee"}
        self.member(returned, 120)
        self.assertFalse(self.ns["pilot_activity"].view(120)["active"])
        self.assertFalse(self.ns["pilot_attendance"].away)
        # A repeated seat timestamp is not a new event, but its check-in colors
        # still belong to this same verified person and must stay fresh.
        self.member({**returned, "username": "EMPLOYEE"}, 130)
        self.assertEqual(self.ns["pilot_state"]["last_status"], 130)
        self.checkin(alert(deadline=WALL + 630))
        self.ns["show_checkin_popup"].assert_called_once()

    def test_subsecond_clock_offset_does_not_drop_initial_round_popup(self):
        self.ns["pilot_clock"] = SourceClock(lambda: WALL - 0.5, self.time.monotonic)
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert())
        self.ns["show_checkin_popup"].assert_called_once()
        popup = self.ns["show_checkin_popup"].call_args.args[0]
        self.assertEqual(popup["remaining"], 600)
        self.assertEqual(popup["deadline"], WALL + 600)
        self.member(person("กลับที่นั่ง", -10, rounds=["green", "gray", "gray"]), 160)
        self.time.value = 520
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_measured_clock_uncertainty_reaches_live_and_restore_handlers_for_all_rounds(self):
        for rnd in (1, 2, 3):
            for generation in (0, 1):
                with self.subTest(round=rnd, generation=generation):
                    self.setUp()
                    header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
                    self.assertTrue(self.ns["pilot_clock"].accept_date(header, 100, 102.8))
                    self.time.value = 102.8
                    rounds = ["gray"] * 3
                    rounds[rnd - 1] = "red"
                    self.member(person("กลับที่นั่ง", -10, rounds))
                    packet = alert(generation, WALL + 603.7, round=rnd,
                                   alert_id=f"EMPLOYEE|2026-12-05|night|{rnd}|{generation}")
                    self.checkin(packet)
                    self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
                    self.assertEqual(self.ns["pilot_attendance"].alert, packet)
                    # Identity restoration must receive the measured uncertainty,
                    # too; an immediate silent restart must retain this window.
                    self.ns["pilot_state"]["name"] = None
                    self.ns["pilot_attendance"] = AttendanceGate()
                    self.call("pilot_identity")
                    self.assertEqual(self.ns["pilot_attendance"].alert, packet)
                    self.assertEqual(self.ns["pilot_attendance"].monotonic_deadline, 702.8)
                    self.member(person("กลับที่นั่ง", -10, rounds), 202.8)
                    self.checkin(packet)
                    self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
                    self.member(person("กลับที่นั่ง", -10, rounds), 522.799)
                    self.call("pilot_tick")
                    self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
                    self.time.value = 522.8
                    self.call("pilot_tick")
                    self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)
                    self.assertEqual(self.ns["show_checkin_popup"].call_args.args[0]["remaining"], 180)
                    rounds[rnd - 1] = "green"
                    self.member(person("กลับที่นั่ง", -10, rounds), 523)
                    self.assertIsNone(self.ns["pilot_attendance"].monotonic_deadline)
                    self.checkin(packet)
                    self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)

    def test_waiting_is_silent_then_return_pops_once_before_three_minute_reminder(self):
        self.member(person())
        self.checkin(alert(deadline=None, waiting_for_return=True, away=True))
        self.ns["show_checkin_popup"].assert_not_called()
        self.member(person("กลับที่นั่ง", 20), 120)
        self.checkin(alert(1, WALL + 620))
        self.ns["show_checkin_popup"].assert_called_once()
        initial = self.ns["show_checkin_popup"].call_args.args[0]
        self.assertFalse(initial["reminder"])
        self.assertEqual(initial["remaining"], 600)
        self.assertEqual(initial["monotonic_deadline"], 720)
        self.checkin(alert(1, WALL + 620))
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
        self.member(person("กลับที่นั่ง", 20), 539.999)
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
        self.time.value = 540
        self.call("pilot_tick")
        popup = self.ns["show_checkin_popup"].call_args.args[0]
        self.assertTrue(popup["reminder"])
        self.assertEqual(popup["remaining"], 180)
        self.checkin(alert(1, WALL + 620, reminder=True, remaining=180))
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)

    def test_checked_green_suppresses_inflight_initial_return_popup_and_reminder(self):
        self.member(person("กลับที่นั่ง", -10, rounds=["green", "gray", "gray"]))
        self.checkin(alert())
        self.ns["show_checkin_popup"].assert_not_called()
        self.assertIsNone(self.ns["pilot_attendance"].monotonic_deadline)
        self.member(person("กลับที่นั่ง", -10, rounds=["green", "gray", "gray"]), 520)
        self.call("pilot_tick")
        self.ns["show_checkin_popup"].assert_not_called()

    def test_foreign_identity_or_source_green_cannot_complete_personal_window(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert(1))
        invalid = [
            {**person("กลับที่นั่ง", 1, ["green", "gray", "gray"]), "username": "OTHER"},
            {**person("กลับที่นั่ง", 1, ["green", "gray", "gray"]), "status_source": "temporary"},
            {**person("กลับที่นั่ง", 1, ["green", "gray", "gray"]), "source_mode": "snapshot"},
            {**person("กลับที่นั่ง", 1, ["green", "gray", "gray"]), "snapshot_mode": True},
        ]
        for info in invalid:
            self.member(info, 110)
            self.assertIsNotNone(self.ns["pilot_attendance"].monotonic_deadline)
            self.assertFalse(self.ns["pilot_attendance"].completed)
            self.assertEqual(self.ns["pilot_state"]["info"]["username"], "EMPLOYEE")
        self.member(person("กลับที่นั่ง", -10), 520)
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)

    def test_green_after_return_stops_reminder_and_closes_existing_checkin_popup(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert())
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
        self.member(person("กลับที่นั่ง", -10, rounds=["green", "gray", "gray"]), 400)
        self.ns["close_checkin_popup"].assert_called_with(clear_alert=True)
        self.member(person("กลับที่นั่ง", -10, rounds=["green", "gray", "gray"]), 520)
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_clear_without_green_does_not_claim_completion(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert(1))
        self.call("on_checkin_alert_clear", {"round": 1})
        self.drain()
        self.assertIsNotNone(self.ns["pilot_attendance"].monotonic_deadline)
        self.assertFalse(self.ns["pilot_attendance"].completed)

    def test_standalone_clear_saves_confirmed_completion(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert(1))
        self.ns["pilot_state"]["info"]["rounds"][0] = "green"
        self.call("on_checkin_alert_clear", {"round": 1})
        self.drain()
        stored = self.prefs.data["pilot_timers"]["attendance"]
        self.assertEqual(stored["completed"], [alert(1)["alert_id"].rsplit("|", 1)[0]])
        self.assertIsNone(self.ns["pilot_attendance"].monotonic_deadline)

    def test_freshness_is_required_for_attendance_but_not_clock_continuity(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert(1))
        self.time.value = 520
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)
        self.member(person("กลับที่นั่ง", -10))
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)

    def test_away_transition_closes_checkin_popup_and_suppresses_local_reminder(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert())
        self.ns["close_checkin_popup"].reset_mock()
        self.member(person("กินข้าว", 20), 120)
        self.ns["close_checkin_popup"].assert_called_once_with()
        self.member(person("กินข้าว", 20), 520)
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_delayed_at_seat_alert_cannot_reopen_popup_during_newer_meal(self):
        self.member(person("กลับที่นั่ง", -10))
        self.member(person("กินข้าว", 20), 120)
        self.checkin(alert())
        self.ns["show_checkin_popup"].assert_not_called()
        self.assertTrue(self.ns["pilot_attendance"].away)
        self.member(person("กินข้าว", 20), 520)
        self.checkin(alert(reminder=True))
        self.ns["show_checkin_popup"].assert_not_called()
        self.assertFalse(self.ns["pilot_attendance"].reminder_shown)

    def test_member_handler_captures_arrival_time_before_tk_queue_delay(self):
        self.call("on_members_status", {"room": "Room A", "current_round": 1, "people": {"EMPLOYEE": person()}})
        self.time.value = 110
        self.drain()
        self.assertEqual(self.ns["pilot_activity"].view(110)["remaining"], 345)

    def test_another_room_or_person_cannot_drive_personal_clock(self):
        self.call("on_members_status", {"room": "Room B", "people": {"EMPLOYEE": person()}})
        self.drain()
        self.assertFalse(self.ns["pilot_activity"].view(100)["active"])
        self.call("on_members_status", {"room": "Room A", "people": {"OTHER": person()}})
        self.drain()
        self.assertFalse(self.ns["pilot_activity"].view(100)["active"])

    def test_unchanged_ticks_skip_snapshots_but_warning_is_saved_and_deadline_restores(self):
        self.member(person())
        count = len(self.prefs.writes)
        with patch.object(self.ns["pilot_activity"], "dump", wraps=self.ns["pilot_activity"].dump) as activity_dump, \
                patch.object(self.ns["pilot_attendance"], "dump", wraps=self.ns["pilot_attendance"].dump) as attendance_dump:
            for t in (101, 102, 103):
                self.time.value = t
                self.call("pilot_tick")
            activity_dump.assert_not_called()
            attendance_dump.assert_not_called()
        self.assertEqual(len(self.prefs.writes), count)
        self.ns["pilot_state"]["name"] = None
        self.ns["pilot_activity"] = ActivityClock()
        self.ns["pilot_attendance"] = AttendanceGate()
        self.time.value = 120
        self.call("pilot_identity")
        self.assertEqual(self.ns["pilot_activity"].view(120)["remaining"], 335)
        self.time.value = 365
        self.call("pilot_tick")
        self.assertEqual(self.prefs.data["pilot_timers"]["activity"]["warned"], ["near"])
        self.assertEqual(len(self.prefs.writes), count + 1)

    def test_identity_change_never_loads_previous_person_timer(self):
        self.member(person())
        self.ns["state"]["name"] = "OTHER"
        self.call("pilot_identity")
        self.assertFalse(self.ns["pilot_activity"].view(100)["active"])

    def test_employee_double_click_joins_clicked_row_not_old_selection(self):
        tree = self.ns["room_tree"]
        tree.identify_region.return_value = "cell"
        tree.identify_row.return_value = "clicked"
        tree.selection.return_value = ("old",)
        self.call("enter_room_on_double_click", SimpleNamespace(x=5, y=30))
        tree.selection_set.assert_called_once_with("clicked")
        tree.focus.assert_called_once_with("clicked")
        self.ns["join_selected"].assert_called_once_with()

    def test_employee_double_click_heading_or_blank_does_not_join(self):
        tree = self.ns["room_tree"]
        for region, row in (("heading", "clicked"), ("separator", "clicked"), ("cell", "")):
            tree.identify_region.return_value, tree.identify_row.return_value = region, row
            self.call("enter_room_on_double_click", SimpleNamespace(x=5, y=30))
        tree.selection_set.assert_not_called()
        self.ns["join_selected"].assert_not_called()

    def bound_person(self, **extra):
        return {**person(), "status_source": "admin_telegram", "source_revision": "revision-one",
                "user_id": "1234567890", "activity_limit_seconds": 480,
                "attendance_available": True, "attendance_cycle": "2026-12-05T13:00:00+00:00",
                "current_round": 2, **extra}

    def bound_alert(self, **extra):
        return {**alert(), "alert_id": "revision-one:1234567890|2026-12-05|night|1|0",
                "status_source": "admin_telegram", "source_revision": "revision-one",
                "user_id": "1234567890", "attendance_cycle": "2026-12-05T13:00:00+00:00", **extra}

    def test_explicit_binding_change_retires_only_automatic_state_even_when_feed_missing(self):
        self.member(person("กลับที่นั่ง", -10))
        self.checkin(alert())
        self.member(person("กินข้าว", 10), 110)
        self.ns["close_popup"] = Mock()  # Manual admin calls have a separate window.
        self.member(self.bound_person(match="source_unavailable"), 120)
        self.assertFalse(self.ns["pilot_activity"].view(120)["active"])
        self.assertIsNone(self.ns["pilot_attendance"].alert)
        self.assertIsNone(self.ns["checkin_state"]["alert"])
        self.ns["close_popup"].assert_not_called()
        self.assertEqual(self.ns["pilot_activity"].scope, ("admin_telegram", "revision-one", "1234567890"))

    def test_lobby_return_poll_releases_held_initial_once_for_both_sources(self):
        for bound in (False, True):
            with self.subTest(bound=bound):
                self.setUp()
                away = self.bound_person() if bound else person()
                returned = {**away, "activity": "กลับที่นั่ง", "since": person("กลับที่นั่ง", 20)["since"]}
                packet = (self.bound_alert(alert_id="revision-one:1234567890|2026-12-05|night|1|1",
                                           deadline=WALL + 620) if bound else alert(1, WALL + 620))
                self.member(away)
                self.ns["state"]["room"] = None
                self.time.value = 120
                self.checkin(packet)
                self.ns["show_checkin_popup"].assert_not_called()
                self.time.value = 121
                with patch.object(self.ns["pilot_attendance"], "dump", wraps=self.ns["pilot_attendance"].dump) as snapshots:
                    self.call("pilot_member_status", returned, 121)
                    snapshots.assert_called_once()
                self.assertTrue(self.prefs.data["pilot_timers"]["attendance"]["initial_shown"])
                self.ns["show_checkin_popup"].assert_called_once()
                shown = self.ns["show_checkin_popup"].call_args.args[0]
                self.assertEqual((shown["reminder"], shown["remaining"], shown["monotonic_deadline"]),
                                 (False, 599, 720))
                self.call("pilot_member_status", returned, 121)
                self.checkin(packet)
                self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_held_return_waits_for_fresh_same_cycle_status_and_never_replays_checked_or_old_return(self):
        cases = ({"attendance_available": False}, {"match": "source_unavailable"},
                 {"rounds": ["green", "gray", "gray"]},
                 {"since": person("กลับที่นั่ง", 21)["since"]},
                 {"attendance_cycle": "2026-12-04T13:00:00+00:00"})
        for extra in cases:
            with self.subTest(extra=extra):
                self.setUp()
                self.member(self.bound_person())
                packet = self.bound_alert(alert_id="revision-one:1234567890|2026-12-05|night|1|1",
                                          deadline=WALL + 620)
                self.time.value = 120
                self.checkin(packet)
                returned = self.bound_person(activity="กลับที่นั่ง", since=person("กลับที่นั่ง", 20)["since"])
                self.member({**returned, **extra}, 122)
                self.ns["show_checkin_popup"].assert_not_called()
                if extra.get("attendance_available") is False or extra.get("match") == "source_unavailable":
                    # A duplicate return becomes usable once attendance is fresh.
                    self.member(returned, 123)
                    self.ns["show_checkin_popup"].assert_called_once()
                else:
                    if "rounds" in extra:
                        self.checkin(packet)
                    self.member({**returned, **extra}, 123)
                    self.call("pilot_tick")
                    self.ns["show_checkin_popup"].assert_not_called()

    def test_attendance_only_binding_accepts_rounds_without_activity_and_exact_cycle_green_completes(self):
        self.member(self.bound_person(activity="", since=""))
        self.assertFalse(self.ns["pilot_activity"].view(100)["active"])
        self.assertEqual(self.ns["pilot_state"]["last_status"], 100)
        self.assertEqual(self.ns["status_info"]["round"], 2)  # Original room round is1.
        self.checkin(self.bound_alert())
        self.ns["show_checkin_popup"].assert_called_once()
        self.member(self.bound_person(activity="", since="", rounds=["green", "gray", "gray"]), 110)
        self.assertIsNone(self.ns["pilot_attendance"].monotonic_deadline)
        self.assertIsNone(self.ns["checkin_state"]["alert"])

    def test_previous_cycle_green_or_wrong_route_alert_cannot_complete_or_trigger_current_round(self):
        self.member(self.bound_person(activity="", since=""))
        self.checkin(self.bound_alert())
        self.member(self.bound_person(activity="", since="", rounds=["green", "gray", "gray"],
                                      attendance_cycle="2026-12-04T13:00:00+00:00"), 110)
        self.assertIsNotNone(self.ns["pilot_attendance"].monotonic_deadline)
        for packet in (alert(), self.bound_alert(source_revision="other"),
                       self.bound_alert(user_id="7437856234")):
            self.checkin(packet)
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_newer_test_group_post_closes_the_pending_popup_without_a_reminder(self):
        cycle = "2026-12-05T13:00:00+00:00"
        first = self.bound_alert(alert_id="1234567890:revision-one@000000000042|2026-12-05|night|1|0",
                                 attendance_cycle=cycle + "#42")
        self.member(self.bound_person(activity="", since="", attendance_cycle=cycle + "#42"))
        self.checkin(first)
        self.assertEqual(self.ns["checkin_state"]["alert"]["alert_id"], first["alert_id"])
        # An older or the same post leaves the popup alone.
        self.member(self.bound_person(activity="", since="", attendance_cycle=cycle + "#41"), 105)
        self.assertIsNotNone(self.ns["checkin_state"]["alert"])
        # The tester posts again and checks it before Bell alerts it: the status
        # names post 44, so post 42's popup closes and never reminds.
        self.member(self.bound_person(activity="", since="", attendance_cycle=cycle + "#44",
                                      rounds=["gray", "green", "gray"]), 110)
        self.assertIsNone(self.ns["checkin_state"]["alert"])
        self.member(self.bound_person(activity="", since="", attendance_cycle=cycle + "#44",
                                      rounds=["gray", "green", "gray"]), 520)
        self.time.value = 530
        self.call("pilot_tick")
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 1)

    def test_return_to_newer_test_group_post_replaces_the_older_popup(self):
        cycle, ident = "2026-12-05T13:00:00+00:00", "1234567890:revision-one@%012d|2026-12-05|night|1|%d"
        self.member(self.bound_person(activity="", since="", attendance_cycle=cycle + "#42"))
        self.checkin(self.bound_alert(alert_id=ident % (42, 0), attendance_cycle=cycle + "#42"))
        self.assertIsNotNone(self.ns["checkin_state"]["alert"])
        # Returning to post 44 opens its popup and closes post 42's popup.
        self.time.value = 150
        self.checkin(self.bound_alert(alert_id=ident % (44, 1), attendance_cycle=cycle + "#44",
                                      deadline=WALL + 650))
        self.assertEqual(self.ns["checkin_state"]["alert"]["alert_id"], ident % (44, 1))
        self.assertEqual(self.ns["show_checkin_popup"].call_count, 2)

    def test_unavailable_same_binding_keeps_activity_clock_and_suppresses_attendance_freshness(self):
        self.member(self.bound_person())
        self.member(self.bound_person(match="source_unavailable"), 110)
        self.assertTrue(self.ns["pilot_activity"].view(110)["active"])
        self.assertEqual(self.ns["pilot_activity"].view(110)["remaining"], 465)
        self.assertEqual(self.ns["pilot_state"]["last_status"], 0)
        self.member(None, 120)
        self.assertTrue(self.ns["pilot_activity"].view(120)["active"])

    def test_bound_restore_keeps_eight_minute_limit_and_blocks_legacy_alert(self):
        self.member(self.bound_person())
        self.ns["pilot_state"]["name"] = None
        self.ns["pilot_activity"] = ActivityClock()
        self.ns["pilot_attendance"] = AttendanceGate()
        self.time.value = 120
        self.call("pilot_identity")
        self.assertEqual(self.ns["pilot_activity"].view(120)["remaining"], 455)
        self.checkin(alert())
        self.ns["show_checkin_popup"].assert_not_called()

    def test_explicit_clear_returns_to_original_without_reusing_bound_timer(self):
        self.member(self.bound_person())
        self.member({"match": "none", "status_source": "legacy_readonly", "source_revision": None}, 110)
        self.assertFalse(self.ns["pilot_activity"].view(110)["active"])
        self.member(person("ปวดน้อย", 20), 120)
        self.assertEqual(self.ns["pilot_activity"].view(120)["remaining"], 355)

    def load_lobby_helper(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                      and node.name == "pilot_lobby_poll")
        exec(compile(ast.Module(body=[helper], type_ignores=[]), str(SOURCE), "exec"), self.ns)
        self.ns["threading"] = Mock()
        self.ns["read_person"] = Mock()
        self.ns["sio"] = Mock()
        self.ns["pilot_state"].update(lobby_busy=False, lobby_poll=0)

    def test_bound_lobby_reads_own_authenticated_status_and_return_stops_timer(self):
        self.load_lobby_helper()
        self.member(self.bound_person())
        self.ns["state"]["room"] = None
        self.ns["sio"].call.return_value = {"ok": True, "person": self.bound_person(
            activity="กลับที่นั่ง", since=datetime.fromtimestamp(WALL + 20, timezone.utc).isoformat())}
        self.time.value = 120
        self.call("pilot_lobby_poll")
        work = self.ns["threading"].Thread.call_args.kwargs["target"]
        self.call("pilot_lobby_poll")
        self.ns["threading"].Thread.assert_called_once()  # One in-flight request.
        work()
        self.ns["sio"].call.assert_called_once_with("own_source_status", {"name": "EMPLOYEE"}, timeout=10)
        self.ns["read_person"].assert_not_called()
        self.drain()
        self.assertFalse(self.ns["pilot_activity"].view(120)["active"])
        self.assertFalse(self.ns["pilot_state"]["lobby_busy"])

    def test_bound_lobby_outage_preserves_known_clock_and_never_falls_back(self):
        self.load_lobby_helper()
        self.member(self.bound_person())
        self.ns["state"]["room"] = None
        self.ns["sio"].call.side_effect = TimeoutError()
        self.call("pilot_lobby_poll")
        self.ns["threading"].Thread.call_args.kwargs["target"]()
        self.drain()
        self.assertTrue(self.ns["pilot_activity"].view(100)["active"])
        self.assertFalse(self.ns["pilot_state"]["lobby_busy"])
        self.ns["read_person"].assert_not_called()

    def test_late_original_lobby_response_cannot_overwrite_new_binding(self):
        self.load_lobby_helper()
        self.member(person())
        self.ns["state"]["room"] = None
        self.ns["read_person"].return_value = person("กลับที่นั่ง", 20)
        self.call("pilot_lobby_poll")
        old_work = self.ns["threading"].Thread.call_args.kwargs["target"]
        self.call("pilot_member_status", self.bound_person(), 100)
        self.time.value = 120
        old_work()
        self.drain()
        self.assertEqual(self.ns["pilot_activity"].scope[0], "admin_telegram")
        self.assertTrue(self.ns["pilot_activity"].view(120)["active"])

    def test_every_employee_identify_and_join_path_advertises_person_source_support(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        messages = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "sio"
                    and node.func.attr == "emit" and len(node.args) >= 2
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value in {"set_identity", "join_room_member"}):
                self.assertIsInstance(node.args[1], ast.Dict)
                fields = {key.value: value for key, value in zip(node.args[1].keys, node.args[1].values)
                          if isinstance(key, ast.Constant)}
                self.assertIs(fields["supports_person_sources"].value, True)
                messages.append(node)
        self.assertEqual(len(messages), 4)


class SourceClockTests(unittest.TestCase):
    def test_auth_protected_health_date_calibrates_without_credentials(self):
        for code in (401, 403):
            with self.subTest(code=code):
                fake = FakeTime()
                clock = SourceClock(fake.time, fake.monotonic)
                body = io.BytesIO(b"Authentication required")
                header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
                error = HTTPError("https://goldenbell.jed89.com/health", code, "Protected", {"Date": header}, body)
                def fail(request, timeout):
                    fake.value = 100.2
                    raise error
                with patch("pilot_clock.urllib.request.urlopen", side_effect=fail) as fetch:
                    self.assertTrue(clock.calibrate())
                request = fetch.call_args.args[0]
                self.assertEqual(request.get_method(), "HEAD")
                self.assertEqual(request.full_url, "https://goldenbell.jed89.com/health")
                self.assertNotIn("Authorization", request.headers)
                self.assertAlmostEqual(clock.uncertainty, .6)
                self.assertTrue(body.closed)

    def test_wall_clock_jump_cannot_change_monotonic_clock(self):
        fake = FakeTime()
        clock = SourceClock(fake.time, fake.monotonic)
        fake.time = lambda: WALL + 9000
        fake.value = 140
        self.assertEqual(clock.now(), WALL + 40)

    def test_http_date_records_midpoint_and_one_second_header_precision(self):
        fake = FakeTime()
        clock = SourceClock(fake.time, fake.monotonic)
        header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
        self.assertTrue(clock.accept_date(header, 100, 101))
        self.assertEqual(clock.now(100.5), WALL + .5)
        self.assertEqual(clock.now(101), WALL + 1)
        self.assertEqual(clock.uncertainty, 1)

    def test_invalid_slow_or_reversed_samples_leave_previous_clock_unchanged(self):
        fake = FakeTime()
        clock = SourceClock(fake.time, fake.monotonic)
        header = format_datetime(datetime.fromtimestamp(WALL, timezone.utc), usegmt=True)
        for value, sent, received in (("bad", 100, 101), (None, 100, 101),
                                      (header, 100, 103.001), (header, 101, 100)):
            self.assertFalse(clock.accept_date(value, sent, received))
        self.assertEqual(clock.now(120), WALL + 20)
        self.assertIsNone(clock.uncertainty)


if __name__ == "__main__":
    unittest.main()
