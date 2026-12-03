"""Silent activity timing: source quota is real; five seconds are visual only."""
import math

from checkin_countdown import ServerClock, number

DISPLAY_ADVANCE = 5.0
WARN_BEFORE = 90.0
ACTIVITIES = {"กินข้าว", "ปวดหนัก", "ปวดน้อย"}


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
    now = received_at if now is None else now
    synced = clock.deadline(real, now) if clock is not None else None
    real_local = synced if synced is not None else received_at + real - stamp
    return real_local, real_local + display - real


class ActivityCountdown:
    PHASES = {"running", "overdue", "idle", "unavailable"}

    def __init__(self, clock=None, stale_after=5.0):
        self.clock = clock if clock is not None else ServerClock()
        self.stale_after = float(stale_after)
        self.clear()

    def clear(self):
        """Clear a departed route/connection without resetting the shared clock."""
        self.payload = None
        self.received_at = None
        self.connected = True
        self.closed_ids = set()

    reset = clear

    def disconnect(self):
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
        previous = self.payload
        if previous is not None:
            if stamp < previous["server_now"] or received_at < self.received_at:
                return False
            if active and identifier == previous["event_id"] and any(
                    payload.get(key) != previous.get(key) for key in (
                        "deadline", "display_deadline", "started_at", "limit", "activity", "user_id", "source_id")):
                return False
            if phase == "idle" and previous["event_id"]:
                self.closed_ids.add(previous["event_id"])
                if len(self.closed_ids) > 64:
                    self.closed_ids = {previous["event_id"]}
        if active and identifier in self.closed_ids:
            return False
        self.payload = {key: payload.get(key) for key in (
            "phase", "event_id", "activity", "user_id", "source_id", "since", "started_at", "limit", "deadline",
            "display_deadline", "server_now", "remaining", "actual_remaining", "over", "route_key")}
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
        if not self.connected or not 0 <= now - self.received_at <= self.stale_after:
            return hidden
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
