"""Local monotonic wall clock, optionally calibrated by the existing service Date header.

HTTP Date has one-second precision. This is not a claim of zero network delay.
No credentials, new data source, or production configuration are involved.
"""
from email.utils import parsedate_to_datetime
import math
import threading
import time
import urllib.request
import urllib.error


class SourceClock:
    def __init__(self, wall=time.time, monotonic=time.monotonic):
        self._mono = monotonic
        self.anchor_mono = monotonic()
        self.anchor_wall = wall()
        self.uncertainty = None
        self._lock = threading.Lock()

    def now(self, mono=None):
        mono = self._mono() if mono is None else mono
        with self._lock:
            return self.anchor_wall + mono - self.anchor_mono

    def accept_date(self, header, sent, received):
        try:
            value = parsedate_to_datetime(header).timestamp()
        except (ValueError, TypeError, OverflowError):
            return False
        if not math.isfinite(value) or not 0 <= received - sent <= 3:
            return False
        with self._lock:
            self.anchor_mono = (sent + received) / 2
            self.anchor_wall = value + .5
            self.uncertainty = .5 + (received - sent) / 2
        return True

    def calibrate(self):
        """Bounded read-only request to the already selected Golden Bell service."""
        try:
            sent = self._mono()
            req = urllib.request.Request('https://goldenbell.jed89.com/health', method='HEAD',
                                         headers={'Cache-Control': 'no-cache', 'User-Agent': 'GoldenBellLocalTrial'})
            try:
                response = urllib.request.urlopen(req, timeout=4)
            except urllib.error.HTTPError as response_error:
                # An auth-protected health response still supplies the server Date.
                response = response_error
            with response:
                received = self._mono()
                return self.accept_date(response.headers.get('Date'), sent, received)
        except Exception:
            return False
