"""Local timers for one explicitly selected source; no statistic writes.

An accepted source timestamp is anchored to monotonic time once. Missing data and
disconnects never mean that a person returned. Only a newer explicit seat record
can end an activity. The five-second display margin never changes actual overdue.
"""
from datetime import datetime
import math
import re
import time


QUOTAS = {"ปวดน้อย": 360, "ปวดหนัก": 1200, "กินข้าว": 1800}
AT_SEAT = "กลับที่นั่ง"
DISPLAY_ADVANCE = 5.0
WARN_BEFORE = 90.0


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _times(mono, wall):
    mono = time.monotonic() if mono is None else mono
    wall = time.time() if wall is None else wall
    if not _number(mono) or not _number(wall):
        raise ValueError("A finite monotonic and wall-clock sample is required")
    return float(mono), float(wall)


def source_timestamp(value):
    """Never guess a date, timezone, or seconds from a display-only HH:MM value."""
    if not isinstance(value, str) or len(value) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        stamp = parsed.timestamp()
        return stamp if math.isfinite(stamp) and stamp > 0 else None
    except (ValueError, OverflowError, OSError):
        return None


class ActivityClock:
    def __init__(self):
        self.clear()

    def clear(self):
        self.event = None
        self.username = None
        self.user_id = None
        self.watermark = 0.0
        self.connected = True
        self.warned = set()
        self.scope = None

    reset = clear

    def set_connected(self, connected):
        self.connected = bool(connected)

    @staticmethod
    def source_scope(info):
        """Validate a server-selected source without guessing a route or identity."""
        if (not isinstance(info, dict) or info.get("snapshot_mode") is True
                or info.get("source_mode", "live") != "live"):
            return None
        source = info.get("status_source", "legacy_readonly")
        revision = info.get("source_revision")
        if source == "legacy_readonly":
            return (source, None, None) if revision is None else None
        if source != "admin_telegram":
            return None
        uid = info.get("user_id")
        if (not isinstance(revision, str) or not revision or len(revision) > 256
                or any(ord(char) < 32 for char in revision)
                or not isinstance(uid, str) or not uid.isascii() or not uid.isdecimal()
                or len(uid) > 20 or int(uid) <= 0):
            return None
        return source, revision, uid

    def select_source(self, info):
        """Only authoritative personal status may retire the previous route."""
        scope = self.source_scope(info)
        if scope is None or scope == self.scope:
            return False
        # An empty/missing legacy result cannot unbind a previously selected feed.
        if (self.scope and self.scope[0] == "admin_telegram"
                and "status_source" not in info):
            return False
        if (self.scope and self.scope[0] == scope[0] == "admin_telegram"
                and self.scope[1] == scope[1] and self.scope[2] != scope[2]):
            return False  # One immutable binding revision cannot change identity.
        changed = self.scope is not None
        connected = self.connected
        self.clear()
        self.scope, self.connected = scope, connected
        return changed

    def accept(self, info, received_mono=None, wall_now=None):
        mono, wall = _times(received_mono, wall_now)
        scope = self.source_scope(info)
        if (scope is None or info.get("match") != "ok"
                or (self.scope is not None and self.scope != scope)):
            return False
        bound = scope[0] == "admin_telegram"
        name, act = info.get("username"), info.get("activity")
        stamp = source_timestamp(info.get("since"))
        if (not isinstance(name, str) or not name or len(name) > 512
                or act not in {*QUOTAS, AT_SEAT} or stamp is None or stamp > wall + 5
                or stamp < self.watermark):
            return False
        # The original source can change letter case without changing the person.
        # Keep full-name equality, UID binding and event ordering; never match a
        # short name, another suffix, or a merely similar employee name here.
        if not bound and self.username is not None and name.casefold() != self.username.casefold():
            return False
        uid = info.get("user_id")
        if uid is not None and (isinstance(uid, bool) or not isinstance(uid, (str, int))):
            return False
        uid = None if uid is None else str(uid)
        if self.user_id is not None and uid != self.user_id:
            return False
        quota = QUOTAS.get(act)
        if bound and act != AT_SEAT:
            quota = info.get("activity_limit_seconds")
            if type(quota) is not int or not 1 <= quota <= 86400:
                return False
        if stamp == self.watermark:
            # Duplicate active observations cannot reset the deadline. A different
            # status at the exact same timestamp is ambiguous, not proof of return.
            return bool(self.event and act == self.event["activity"]
                        and info["since"] == self.event["since"]
                        and quota == self.event["limit"])
        self.scope = scope
        self.username, self.user_id = name, uid
        self.watermark = stamp
        if act == AT_SEAT:
            self.event = None
            self.warned.clear()
            return True
        self.event = {"username": name, "user_id": uid, "activity": act,
                      "status_source": scope[0], "source_revision": scope[1],
                      "activity_limit_seconds": quota,
                      "since": info["since"], "started_at": stamp, "limit": quota,
                      "deadline": stamp + quota,
                      "monotonic_deadline": mono + stamp + quota - wall,
                      "event_id": (f"{scope[1]}|{uid}|{act}|{stamp:.6f}" if bound
                                   else f"{name}|{act}|{stamp:.6f}")}
        self.warned.clear()
        return True

    def view(self, now=None):
        now = time.monotonic() if now is None else now
        hidden = {"active": False, "activity": "", "remaining": None,
                  "real_remaining": None, "connected": self.connected,
                  "over": False, "warning": False, "event_id": ""}
        if self.event is None or not _number(now):
            return hidden
        event = self.event
        real = event["monotonic_deadline"] - now
        display = real - DISPLAY_ADVANCE
        return {**event, "active": True, "connected": self.connected,
                "remaining": math.ceil(display), "real_remaining": real,
                "elapsed": max(0.0, event["limit"] - real), "over": real < 0,
                "warning": display <= WARN_BEFORE,
                "display_deadline": event["deadline"] - DISPLAY_ADVANCE}

    def warning_due(self, now=None):
        view = self.view(now)
        if not view["active"] or not view["warning"]:
            return None
        phase = "overdue" if view["over"] else "near"
        if phase in self.warned:
            return None
        self.warned.add(phase)
        if phase == "overdue":
            self.warned.add("near")  # Starting late should produce only one alert.
        return {**view, "actual_remaining": view["real_remaining"],
                "monotonic_deadline": self.event["monotonic_deadline"] - DISPLAY_ADVANCE}

    def dump(self):
        return {"schema": 2, "username": self.username, "user_id": self.user_id,
                "scope": list(self.scope) if self.scope else None,
                "watermark": self.watermark, "warned": sorted(self.warned),
                "event": None if self.event is None else {
                    key: self.event[key] for key in ("username", "user_id", "activity", "since",
                                                     "status_source", "source_revision",
                                                     "activity_limit_seconds")}}

    def load(self, data, mono=None, wall=None):
        if not isinstance(data, dict) or data.get("schema") not in (1, 2):
            return False
        watermark = data.get("watermark")
        name, uid = data.get("username"), data.get("user_id")
        if (not _number(watermark) or watermark < 0
                or (name is not None and (not isinstance(name, str) or len(name) > 512))
                or (uid is not None and not isinstance(uid, str))
                or not isinstance(data.get("warned"), list)
                or any(value not in {"near", "overdue"} for value in data["warned"])):
            return False
        candidate = ActivityClock()
        scope = data.get("scope")
        if data["schema"] == 2 and scope is not None:
            if not isinstance(scope, list) or len(scope) != 3:
                return False
            scope = tuple(scope)
            if self.source_scope({"status_source": scope[0], "source_revision": scope[1],
                                  "user_id": scope[2]}) != scope:
                return False
            candidate.scope = scope
        elif data["schema"] == 1:
            candidate.scope = ("legacy_readonly", None, None)
        info = data.get("event")
        if info is not None:
            if data["schema"] == 2 and candidate.scope is None:
                return False
            if not isinstance(info, dict) or not candidate.accept({**info, "match": "ok"}, mono, wall):
                return False
            if candidate.watermark != watermark or candidate.username != name or candidate.user_id != uid:
                return False
        else:
            candidate.username, candidate.user_id, candidate.watermark = name, uid, watermark
            if candidate.scope and candidate.scope[0] == "admin_telegram" and uid not in (None, candidate.scope[2]):
                return False
        candidate.warned = set(data["warned"])
        self.__dict__.update(candidate.__dict__)
        return True


# Bell gives every test-group post its own identity: "<uid>:<revision>@<12-digit post>".
_POST = re.compile(r"([1-9][0-9]{0,19}:[A-Za-z0-9_-]{1,160})@([0-9]{12})")
# The status names a test group's newest post after its cycle start: "<start>#<post>".
_CYCLE_POST = re.compile(r"[^#]{1,64}#([1-9][0-9]{0,11})")


def _post(identity):
    """Split a test-group post number from its binding; other identities have none."""
    match = _POST.fullmatch(identity)
    if match and int(match.group(2)) > 0:
        return match.group(1), int(match.group(2))
    return identity, None


def _alert_parts(identifier):
    if not isinstance(identifier, str) or len(identifier) > 1024:
        return None
    parts = identifier.rsplit("|", 4)
    if len(parts) != 5 or not parts[0] or parts[2] not in {"day", "middle", "night"}:
        return None
    try:
        date = datetime.strptime(parts[1], "%Y-%m-%d").date().toordinal()
        rnd, generation = int(parts[3]), int(parts[4])
    except ValueError:
        return None
    if rnd not in {1, 2, 3} or generation < 0:
        return None
    shift_order = {"day": 0, "middle": 1, "night": 2}
    return parts[0], identifier.rsplit("|", 1)[0], (date, shift_order[parts[2]], rnd), generation


class AttendanceGate:
    """Suppress immediate return popups; preserve the server's fixed deadline."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.alert = None
        self.parts = None
        self.monotonic_deadline = None
        self.completed = set()
        self.initial_shown = False
        self.reminder_shown = False
        self.away = False

    clear = reset

    def set_away(self, away):
        self.away = bool(away)

    def _popup(self, now, reminder):
        left = self.monotonic_deadline - now
        if not 0 < left <= 600.001 or self.away:
            return None
        result = {**self.alert, "remaining": max(0, math.ceil(left)),
                  "reminder": reminder, "away": False, "waiting_for_return": False,
                  "monotonic_deadline": self.monotonic_deadline}
        if reminder:
            self.reminder_shown = True
        else:
            self.initial_shown = True
        return result

    def accept(self, alert, mono=None, wall=None, clock_uncertainty=None):
        mono, wall = _times(mono, wall)
        # Only a measured local clock sample may widen the default allowance.
        # SourceClock admits at most3s RTT, so its Date precision + half RTT
        # uncertainty is bounded at2s. Never trust an alert's remaining/offset.
        tolerance = (max(1.0, min(2.0, clock_uncertainty))
                     if _number(clock_uncertainty) and clock_uncertainty >= 0 else 1.0)
        if not isinstance(alert, dict):
            return None
        parts = _alert_parts(alert.get("alert_id"))
        if (parts is None or alert.get("round") != parts[2][2]
                or alert.get("timeout", 600) != 600 or parts[1] in self.completed):
            return None
        if self.parts is not None:
            base, post = _post(parts[0])
            current, current_post = _post(self.parts[0])
            if base != current:
                return None
            if post != current_post:
                # A test-group post is a round of its own: a newer post replaces the
                # last one whatever its round number; an older post never returns.
                if post is not None and current_post is not None and post < current_post:
                    return None
            elif parts[2] < self.parts[2] or (parts[1] == self.parts[1] and parts[3] < self.parts[3]):
                return None
        waiting = alert.get("waiting_for_return") is True
        deadline = alert.get("deadline")
        if waiting:
            if deadline is not None:
                return None
        elif not _number(deadline) or deadline <= 0 or deadline > wall + 600 + tolerance:
            return None
        same = self.alert is not None and alert["alert_id"] == self.alert["alert_id"]
        if same and self.monotonic_deadline is not None:
            if waiting or abs(deadline - self.alert["deadline"]) > 0.001:
                return None
        else:
            self.initial_shown = self.reminder_shown = False
            # HTTP Date is quantized to whole seconds. A valid fresh window can
            # therefore look slightly longer than600s even after calibration.
            # Cap only this first monotonic anchor inside the bounded local
            # clock tolerance. Preserve the original server deadline/ID and
            # never refresh the anchor from duplicate or saved remaining values.
            self.monotonic_deadline = None if waiting else mono + min(600.0, deadline - wall)
        self.alert, self.parts = dict(alert), parts
        self.away = bool(alert.get("away")) or waiting
        if waiting or self.away or self.monotonic_deadline <= mono:
            return None
        if self.monotonic_deadline - mono <= 180:
            return self.tick(mono)
        # A nonzero generation is durable server evidence of a post-return window.
        # Its ten minutes run silently until the seven-minute reminder boundary.
        if parts[3] == 0 and not self.initial_shown:
            return self._popup(mono, False)
        return None

    def tick(self, mono=None):
        mono = time.monotonic() if mono is None else mono
        if (self.alert is None or self.monotonic_deadline is None
                or not _number(mono) or self.reminder_shown or self.away
                or self.parts[1] in self.completed):
            return None
        if 0 < self.monotonic_deadline - mono <= 180:
            return self._popup(mono, True)
        return None

    def complete(self, round=None):
        if self.alert is None or (round is not None and round != self.alert["round"]):
            return False
        self.completed.add(self.parts[1])
        if len(self.completed) > 32:
            self.completed = set(sorted(self.completed)[-32:])
        self.monotonic_deadline = None
        return True

    def supersede(self, cycle):
        """End a test-group post once the status names a newer post.

        Bell names the group's newest post in the attendance cycle ("<start>#<post>").
        A newer post means the pending one can never be the current round again,
        even when Bell never alerts the new post (checked at once), so its popup
        and reminder are over. Ordinary rounds carry no post and never end here.
        """
        match = _CYCLE_POST.fullmatch(cycle) if isinstance(cycle, str) else None
        if match is None or self.alert is None or self.parts[1] in self.completed:
            return False
        current = _post(self.parts[0])[1]
        if current is None or int(match.group(1)) <= current:
            return False
        return self.complete()

    def outdated(self, shown, cycle=None):
        """Whether a shown popup is for an older test-group post than the newest known.

        The newest is the pending alert's post or the post the status names. A
        popup without a post (an ordinary round) is never outdated here.
        """
        parts = _alert_parts(shown.get("alert_id")) if isinstance(shown, dict) else None
        if parts is None or self.parts is None:
            return False
        base, post = _post(parts[0])
        current, newest = _post(self.parts[0])
        if post is None or base != current:
            return False
        match = _CYCLE_POST.fullmatch(cycle) if isinstance(cycle, str) else None
        if match:
            newest = max(newest or 0, int(match.group(1)))
        return newest is not None and post < newest

    def dump(self):
        return {"schema": 1, "alert": self.alert, "completed": sorted(self.completed),
                "initial_shown": self.initial_shown, "reminder_shown": self.reminder_shown,
                "away": self.away}

    def load(self, data, mono=None, wall=None, clock_uncertainty=None):
        if (not isinstance(data, dict) or data.get("schema") != 1
                or not isinstance(data.get("completed"), list)
                or len(data["completed"]) > 32
                or any(not isinstance(value, str) or len(value) > 1024 for value in data["completed"])
                or any(type(data.get(key)) is not bool for key in ("initial_shown", "reminder_shown", "away"))):
            return False
        candidate = AttendanceGate()
        if data.get("alert") is not None:
            candidate.accept(data["alert"], mono, wall, clock_uncertainty=clock_uncertainty)
            if candidate.alert is None:
                return False
        candidate.completed = set(data["completed"])
        candidate.initial_shown = data["initial_shown"]
        candidate.reminder_shown = data["reminder_shown"]
        candidate.away = data["away"]
        if candidate.parts and candidate.parts[1] in candidate.completed:
            candidate.monotonic_deadline = None
        self.__dict__.update(candidate.__dict__)
        return True
