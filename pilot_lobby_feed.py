"""Bounded, credential-free reads of the already selected original public feed.

Used only while a local trial client is outside a room and already has an exact
server-resolved username. Unknown, duplicate, unavailable or snapshot results
return None; they are never evidence that a running activity has ended.
"""
from datetime import datetime
import json
import math
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

STATUS_URL = "https://check-status.jed89.com/api/status"
MAX_BYTES = 4 * 1024 * 1024
TIMEOUT = 3.0
_ACTIVITIES = {"กินข้าว", "ปวดหนัก", "ปวดน้อย", "กลับที่นั่ง"}
_ROUND_STATES = {"gray", "red", "green", "unknown", "dayoff", "offshift"}


def _allowed_url(url):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == "check-status.jed89.com"
                and parsed.port in (None, 443) and parsed.username is None and parsed.password is None
                and parsed.path in ("/api/status", "/api/status/")
                and not parsed.query and not parsed.fragment)
    except (ValueError, TypeError, AttributeError):
        return False


class _SameStatusRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_url(newurl):
            raise HTTPError(req.full_url, code, "Original status redirect rejected", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _uid(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    value = str(value)
    return value if value and len(value) <= 128 else None


def _person(payload, exact_username, expected_uid):
    if (not isinstance(payload, dict) or payload.get("snapshot_mode") not in (None, False)
            or payload.get("source_mode") == "snapshot" or not isinstance(payload.get("people"), list)):
        return None
    matches = [person for person in payload["people"]
               if isinstance(person, dict) and person.get("username") == exact_username]
    if len(matches) != 1:
        return None
    person = matches[0]
    source_uid = _uid(person.get("user_id"))
    if source_uid is None or (expected_uid is not None and source_uid != expected_uid):
        return None
    activity, since = person.get("status"), person.get("since")
    if activity not in _ACTIVITIES or not isinstance(since, str) or len(since) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(since.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.timestamp() <= 0:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    duration = person.get("duration_seconds")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or duration < 0):
        return None
    checkin = person.get("checkin")
    checkin = checkin if isinstance(checkin, dict) else {}
    rounds = []
    for number in (1, 2, 3):
        entry = checkin.get(f"round{number}")
        state = entry.get("status") if isinstance(entry, dict) else "gray"
        rounds.append(state if state in _ROUND_STATES else "unknown")
    result = {"match": "ok", "username": exact_username, "activity": activity,
              "since": since, "duration": int(duration), "rounds": rounds,
              "source_user_id": source_uid, "snapshot_mode": False,
              "source_mode": "live", "status_source": "legacy_readonly"}
    # Baseline room snapshots omit user_id. Do not accidentally lock a clock to
    # an ID that those later room messages cannot supply.
    if expected_uid is not None:
        result["user_id"] = expected_uid
    return result


def read_person(exact_username, expected_uid=None):
    """Return one verified original-feed record or None. Never fuzzy-match names."""
    if (not isinstance(exact_username, str) or not exact_username.strip()
            or len(exact_username) > 512):
        return None
    if expected_uid is not None:
        expected_uid = _uid(expected_uid)
        if expected_uid is None:
            return None
    request = Request(STATUS_URL, method="GET", headers={
        "Accept": "application/json", "Accept-Encoding": "identity", "Cache-Control": "no-cache",
        "User-Agent": "GoldenBell-LocalTrial-OriginalStatus"})
    try:
        started = time.monotonic()
        with build_opener(_SameStatusRedirect()).open(request, timeout=TIMEOUT) as response:
            if response.status != 200 or not _allowed_url(response.geturl()):
                return None
            length = response.headers.get("Content-Length")
            if length is not None and (not str(length).isdigit() or int(length) > MAX_BYTES):
                return None
            if response.headers.get("Content-Encoding", "identity").lower() not in ("", "identity"):
                return None  # No compressed payload can bypass the bounded-body limit.
            chunks, size = [], 0
            reader = getattr(response, "read1", response.read)
            while size <= MAX_BYTES:
                if time.monotonic() - started > TIMEOUT:
                    return None
                chunk = reader(min(65536, MAX_BYTES + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    return None
                chunks.append(chunk)
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        return _person(payload, exact_username, expected_uid)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None
