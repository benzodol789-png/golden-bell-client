"""Silent activity timing: source quota is real; five seconds are visual only."""
import math
import copy
import re

from checkin_countdown import ServerClock, number

DISPLAY_ADVANCE = 5.0
WARN_BEFORE = 90.0
ACTIVITIES = {"กินข้าว", "ปวดหนัก", "ปวดน้อย"}
BASE_EVENT_FIELDS = ("deadline", "display_deadline", "started_at", "limit", "activity", "user_id", "source_id", "route_key")


def verified_clock(payload):
    """Validate an additive, server-verified clock against this exact raw episode."""
    if not isinstance(payload, dict):
        return None
    clock = payload.get("clock")
    keys = {"schema", "kind", "source_id", "user_id", "activity", "recorded_start", "limit",
            "started_at", "deadline", "display_deadline", "evidence"}
    if not isinstance(clock, dict) or set(clock) != keys:
        return None
    evidence = clock["evidence"]
    if (type(clock["schema"]) is not int or clock["schema"] != 1 or clock["kind"] != "bot_success_line"
            or not isinstance(evidence, dict)
            or set(evidence) != {"source_id", "chat_id", "message_id", "message_date"}):
        return None
    for source in (clock["source_id"], evidence["source_id"]):
        if not isinstance(source, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", source) is None:
            return None
    uid = clock["user_id"]
    if (not isinstance(uid, str) or re.fullmatch(r"[1-9][0-9]{0,18}", uid) is None
            or int(uid) > 2**63 - 1 or not isinstance(clock["activity"], str) or clock["activity"] not in ACTIVITIES
            or type(clock["limit"]) is not int or not 60 <= clock["limit"] <= 86400
            or type(evidence["chat_id"]) is not int or not -(2**63) <= evidence["chat_id"] < 0
            or type(evidence["message_id"]) is not int or not 0 < evidence["message_id"] <= 2**63 - 1):
        return None
    if any(clock[key] != payload.get(key) for key in ("source_id", "user_id", "activity", "limit")):
        return None
    values = (clock["recorded_start"], clock["started_at"], clock["deadline"], clock["display_deadline"],
              evidence["message_date"], payload.get("started_at"), payload.get("deadline"), payload.get("display_deadline"),
              payload.get("server_now"))
    if not all(number(value) for value in values):
        return None
    recorded, start, real, display = values[:4]
    if (start <= 0 or not 0 <= recorded - start <= 300 or recorded > payload["server_now"]
            or recorded != payload["started_at"]
            or evidence["message_date"] != recorded
            or not math.isclose(payload["deadline"], recorded + clock["limit"], abs_tol=0.001, rel_tol=0)
            or not math.isclose(payload["display_deadline"], payload["deadline"] - DISPLAY_ADVANCE, abs_tol=0.001, rel_tol=0)
            or not math.isclose(real, start + clock["limit"], abs_tol=0.001, rel_tol=0)
            or not math.isclose(display, real - DISPLAY_ADVANCE, abs_tol=0.001, rel_tol=0)):
        return None
    return copy.deepcopy(clock)


def merge_clock(payload, previous=None):
    """Latch a verified clock without modifying raw fields or accepting a replacement proof."""
    if not isinstance(payload, dict):
        return None
    clock = verified_clock(payload)
    if "clock" in payload and clock is None:
        return None
    if (isinstance(previous, dict) and payload.get("event_id")
            and payload.get("event_id") == previous.get("event_id")):
        if any(payload.get(key) != previous.get(key) for key in BASE_EVENT_FIELDS):
            return None
        retained = verified_clock(previous)
        if retained is not None:
            if clock is not None and clock != retained:
                return None
            clock = retained
    result = dict(payload)
    if clock is not None:
        result["clock"] = clock
    return result


def local_deadlines(payload, received_at, clock=None, now=None):
    """Return monotonic (real, display) deadlines without adding Tk queue delay."""
    if not isinstance(payload, dict) or not number(received_at):
        return None
    real, display, stamp = (payload.get(key) for key in ("deadline", "display_deadline", "server_now"))
    if not all(number(value) for value in (real, display, stamp)):
        return None
    if (stamp <= 0 or not math.isclose(real - display, DISPLAY_ADVANCE, abs_tol=0.001, rel_tol=0)
            or not number(now if now is not None else received_at)):
        return None
    if "clock" in payload:
        verified = verified_clock(payload)
        if verified is None:
            return None
        real, display = verified["deadline"], verified["display_deadline"]
    now = received_at if now is None else now
    synced = clock.deadline(real, now) if clock is not None else None
    real_local = synced if synced is not None else received_at + real - stamp
    return real_local, real_local + display - real


class ActivityCountdown:
    PHASES = {"running", "overdue", "idle", "unavailable"}

    def __init__(self, clock=None):
        self.clock = clock if clock is not None else ServerClock()
        self.clear()

    def clear(self):
        """Clear an explicitly ended activity without resetting the shared clock."""
        self.payload = None
        self.received_at = None
        self.connected = True
        self.closed_ids = set()
        self.active_payload = None

    reset = clear

    def disconnect(self):
        """Mark transport loss without stopping a locally running activity timer."""
        self.connected = False

    def accept(self, payload, received_at):
        if not isinstance(payload, dict) or not number(received_at):
            return False
        phase, identifier, stamp = (payload.get(key) for key in ("phase", "event_id", "server_now"))
        if (phase not in self.PHASES or not number(stamp) or stamp <= 0
                or not isinstance(identifier, str) or len(identifier) > 2048):
            return False
        active = phase in {"running", "overdue"}
        if active:
            real, display, start, remaining, actual = (payload.get(key) for key in (
                "deadline", "display_deadline", "started_at", "remaining", "actual_remaining"))
            limit = payload.get("limit")
            if (not identifier or payload.get("activity") not in ACTIVITIES
                    or not isinstance(payload.get("user_id"), str) or not payload["user_id"].isascii()
                    or not payload["user_id"].isdecimal() or not 1 <= len(payload["user_id"]) <= 20
                    or payload["user_id"].startswith("0")
                    or not isinstance(payload.get("source_id"), str) or not 1 <= len(payload["source_id"]) <= 128
                    or type(limit) is not int or not 60 <= limit <= 86400
                    or not all(number(value) for value in (real, display, start, remaining, actual))
                    or start <= 0 or start > stamp or type(payload.get("over")) is not bool
                    or not math.isclose(real - start, limit, abs_tol=0.001, rel_tol=0)
                    or not math.isclose(real - display, DISPLAY_ADVANCE, abs_tol=0.001, rel_tol=0)
                    or not math.isclose(actual, real - stamp, abs_tol=0.001, rel_tol=0)
                    or not math.isclose(remaining, max(0.0, display - stamp), abs_tol=0.001, rel_tol=0)
                    or payload["over"] != (actual < 0) or (phase == "overdue") != (actual < 0)):
                return False
        elif identifier or any(payload.get(key) is not None for key in (
                "started_at", "limit", "deadline", "display_deadline", "remaining", "actual_remaining")):
            return False
        if not active and "clock" in payload:
            return False
        if active:
            payload = merge_clock(payload, self.active_payload)
            if payload is None:
                return False
        previous = self.payload
        if previous is not None:
            if stamp < previous["server_now"] or received_at < self.received_at:
                return False
            if phase == "idle" and self.active_payload:
                self.closed_ids.add(self.active_payload["event_id"])
                if len(self.closed_ids) > 64:
                    self.closed_ids = {self.active_payload["event_id"]}
        if phase == "unavailable" and self.active_payload:
            retained = copy.deepcopy(self.active_payload)
            retained["server_now"] = float(stamp)
            self.payload = retained
            self.active_payload = copy.deepcopy(retained)
            self.received_at, self.connected = float(received_at), True
            return True
        if active and identifier in self.closed_ids:
            return False
        self.payload = {key: payload.get(key) for key in (
            "phase", "event_id", "activity", "user_id", "source_id", "since", "started_at", "limit", "deadline",
            "display_deadline", "server_now", "remaining", "actual_remaining", "over", "route_key")}
        if "clock" in payload:
            self.payload["clock"] = payload["clock"]
        if active:
            self.active_payload = copy.deepcopy(self.payload)
        elif phase == "idle":
            self.active_payload = None
        self.received_at, self.connected = float(received_at), True
        return True

    def view(self, now):
        hidden = {"phase": "unavailable", "visible": False, "seconds": None, "activity": "",
                  "actual_remaining": None, "over": False, "warning": False, "event_id": ""}
        if self.payload is None or not number(now):
            return hidden
        payload = self.payload
        if payload["phase"] not in {"running", "overdue"}:
            return {**hidden, "phase": payload["phase"]}
        if self.clock.deadline(payload["deadline"], now) is None:
            return {**hidden, "phase": "syncing", "visible": True, "activity": payload["activity"],
                    "event_id": payload["event_id"], "user_id": payload["user_id"],
                    "source_id": payload["source_id"], "route_key": payload["route_key"]}
        real, display = local_deadlines(payload, self.received_at, self.clock, now)
        actual_remaining, display_remaining = real - now, display - now
        return {"phase": "overdue" if actual_remaining < 0 else "running", "visible": True,
                "activity": payload["activity"], "seconds": max(0, math.ceil(display_remaining)),
                "actual_remaining": actual_remaining, "over": actual_remaining < 0,
                "warning": display_remaining <= WARN_BEFORE, "event_id": payload["event_id"],
                "user_id": payload["user_id"], "source_id": payload["source_id"], "route_key": payload["route_key"]}


def label(view):
    if not view.get("visible"):
        return ""
    seconds = view["seconds"]
    if seconds is None:
        return "--:--"
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
