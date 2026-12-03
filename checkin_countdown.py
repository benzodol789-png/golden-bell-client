"""Silent attendance-clock state, independent of Tk, sockets and wall clocks."""
import math


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class SourceScope:
    """Keep automatic popup/countdown events inside one server-selected source."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.key, self.updated_at = None, 0.0
        self.pending, self.retired = [], set()

    def accept(self, payload):
        if not isinstance(payload, dict):
            return False
        key, stamp = payload.get("route_key"), payload.get("server_now")
        if (not isinstance(key, str) or not key or len(key) > 1024
                or not number(stamp) or stamp <= 0 or stamp < self.updated_at):
            return False
        changed = key != self.key
        if changed and self.key is not None:
            self.retired.add(self.key)
        self.retired.discard(key)
        self.key, self.updated_at = key, float(stamp)
        return changed

    def allows(self, payload):
        return isinstance(payload, dict) and payload.get("route_key") == self.key

    def dispatch(self, payload, callback):
        """Called on Tk's thread; retain events that overtake their route event."""
        if self.allows(payload):
            callback()
            return
        key = payload.get("route_key") if isinstance(payload, dict) else None
        if isinstance(key, str) and 0 < len(key) <= 1024 and key not in self.retired:
            self.pending.append((key, callback))
            self.pending = self.pending[-64:]

    def flush(self):
        ready = [callback for key, callback in self.pending if key == self.key]
        self.pending = [(key, callback) for key, callback in self.pending
                        if key != self.key and key not in self.retired]
        for callback in ready:
            callback()


class ServerClock:
    """Estimate server Unix time minus local monotonic time from a bounded RTT."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.offset = None
        self.rtt = None
        self.sample_at = None

    def sample(self, server_now, sent_at, received_at):
        if not all(number(value) for value in (server_now, sent_at, received_at)):
            return False
        rtt = received_at - sent_at
        if server_now <= 0 or not 0 <= rtt <= 3:
            return False
        if self.sample_at is not None and received_at < self.sample_at:
            return False
        if self.sample_at is not None and received_at - self.sample_at < 60 and rtt > self.rtt:
            return False
        self.offset = server_now - (sent_at + received_at) / 2
        self.rtt, self.sample_at = rtt, received_at
        return True

    def deadline(self, server_deadline, now):
        if (not number(server_deadline) or self.sample_at is None
                or not 0 <= now - self.sample_at <= 120):
            return None
        return server_deadline - self.offset


def local_deadline(payload, received_at, clock=None, now=None):
    """Retain fractional seconds and exclude Tk queue delay from the countdown."""
    remaining = payload.get("remaining")
    if not number(remaining) or not number(received_at):
        return None
    now = received_at if now is None else now
    synced = clock.deadline(payload.get("deadline"), now) if clock is not None else None
    return synced if synced is not None else received_at + max(0.0, float(remaining))


class CheckinCountdown:
    PHASES = {"waiting", "running", "completed", "expired", "unavailable"}

    def __init__(self, clock=None, stale_after=5.0):
        self.clock = clock if clock is not None else ServerClock()
        self.stale_after = stale_after
        self.reset()

    def reset(self):
        self.payload = None
        self.received_at = None
        self.connected = True
        self.closed_ids = set()

    def disconnect(self):
        self.connected = False
        self.clock.reset()

    def accept(self, payload, received_at):
        if not isinstance(payload, dict) or not number(received_at):
            return False
        phase, rnd, identifier = payload.get("phase"), payload.get("round"), payload.get("alert_id")
        server_now = payload.get("server_now")
        if (phase not in self.PHASES or type(rnd) is not int or rnd not in range(4)
                or not number(server_now) or server_now <= 0
                or not isinstance(identifier, str) or len(identifier) > 1024):
            return False
        if phase in {"waiting", "running", "expired"} and (not identifier or rnd == 0):
            return False
        if phase in {"running", "expired"}:
            if not number(payload.get("deadline")) or not number(payload.get("remaining")):
                return False
            if not 0 <= payload["remaining"] <= 86400:
                return False
        previous = self.payload
        if previous is not None:
            if server_now < previous["server_now"] or received_at < self.received_at:
                return False
            if (identifier == previous["alert_id"] and phase == "running"
                    and previous.get("deadline") is not None
                    and payload["deadline"] != previous["deadline"]):
                return False  # Resync never grants another ten minutes.
        if identifier in self.closed_ids and phase in {"waiting", "running"}:
            return False
        self.payload = {key: payload.get(key) for key in (
            "round", "alert_id", "phase", "deadline", "server_now", "remaining", "started_at", "reminder_at")}
        self.received_at, self.connected = float(received_at), True
        if phase in {"completed", "expired"} and identifier:
            self.closed_ids.add(identifier)
            if len(self.closed_ids) > 64:
                self.closed_ids = {identifier}
        return True

    def complete(self, identifier, rnd):
        if (self.payload is not None and self.payload["alert_id"] == identifier
                and self.payload["round"] == rnd):
            self.payload = {**self.payload, "phase": "completed", "remaining": None, "deadline": None}
            self.closed_ids.add(self.payload["alert_id"])

    def view(self, now):
        if self.payload is None:
            return {"phase": "none", "round": 0, "seconds": None}
        phase, rnd = self.payload["phase"], self.payload["round"]
        seconds = None
        if phase in {"waiting", "running"} and (
                not self.connected or not 0 <= now - self.received_at <= self.stale_after):
            phase = "unavailable"
        if phase == "running":
            deadline = local_deadline(self.payload, self.received_at, self.clock, now)
            seconds = max(0, math.ceil(deadline - now))
            if seconds == 0:
                phase = "awaiting"  # Only server evidence can declare completion/expiry.
        return {"phase": phase, "round": rnd, "seconds": seconds}


def label(view):
    phase, rnd = view["phase"], view["round"]
    if phase == "running":
        seconds = view["seconds"]
        return f"⏳ เช็คชื่อรอบ {rnd} เหลือ {seconds // 60:02d}:{seconds % 60:02d} นาที"
    if phase == "waiting":
        return f"⏸ รอเริ่มเวลาเช็คชื่อรอบ {rnd} เมื่อกลับที่นั่ง"
    if phase == "expired":
        return f"⌛ ครบเวลาเช็คชื่อรอบ {rnd} แล้ว"
    if phase == "awaiting":
        return "⏳ กำลังรอยืนยันสถานะเช็คชื่อจากระบบ"
    if phase == "unavailable":
        return "⏳ กำลังรอข้อมูลเวลาเช็คชื่อจากเซิร์ฟเวอร์"
    return ""
