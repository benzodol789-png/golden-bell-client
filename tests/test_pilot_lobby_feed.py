"""No real HTTP; the lobby reads only one exact original-feed identity."""
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

import pilot_lobby_feed as feed


def person(**values):
    return {"username": "ODOL-EXAMPLE-789", "user_id": 123, "status": "กลับที่นั่ง",
            "since": "2026-12-05T21:01:04+07:00", "duration_seconds": 7,
            "checkin": {"round1": {"status": "green"}, "round2": {"status": "red"}}, **values}


class Response(io.BytesIO):
    def __init__(self, body, status=200, url=feed.STATUS_URL, **headers):
        super().__init__(body)
        self.status, self.url, self.headers = status, url, headers

    def geturl(self):
        return self.url


class LobbyFeedTests(unittest.TestCase):
    def fetch(self, payload=None, *, response=None, name="ODOL-EXAMPLE-789", uid=None):
        payload = {"people": [person()]} if payload is None else payload
        response = response or Response(json.dumps(payload).encode())
        opener = Mock()
        opener.open.return_value = response
        with patch.object(feed, "build_opener", return_value=opener):
            result = feed.read_person(name, uid)
        self.last_opener = opener
        return result

    def test_exact_original_record_is_normalized_without_new_room_uid_lock(self):
        result = self.fetch()
        self.assertEqual(result["activity"], "กลับที่นั่ง")
        self.assertEqual(result["rounds"], ["green", "red", "gray"])
        self.assertEqual(result["since"], person()["since"])
        self.assertEqual(result["duration"], 7)
        self.assertEqual(result["status_source"], "legacy_readonly")
        self.assertEqual(result["source_user_id"], "123")
        self.assertNotIn("user_id", result)
        request = self.last_opener.open.call_args.args[0]
        self.assertEqual(request.full_url, feed.STATUS_URL)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(self.last_opener.open.call_args.kwargs["timeout"], 3.0)
        self.assertNotIn("Authorization", request.headers)
        self.assertIsNone(request.data)

    def test_exact_full_name_only_never_alias_casefold_or_guess(self):
        for name in ("EXAMPLE", "odol-example-789", " ODOL-EXAMPLE-789", "", "   ", None):
            self.assertIsNone(self.fetch(name=name))
        self.assertIsNone(self.fetch({"people": []}))

    def test_duplicates_fail_closed_even_with_expected_id(self):
        for uid in (None, 123):
            self.assertIsNone(self.fetch({"people": [person(), person(user_id=456)]}, uid=uid))

    def test_expected_id_must_match(self):
        self.assertEqual(self.fetch(uid=123)["user_id"], "123")
        for uid in (456, True, [], ""):
            self.assertIsNone(self.fetch(uid=uid))

    def test_bad_or_snapshot_evidence_does_not_invent_return(self):
        for payload in ({"people": [person()], "snapshot_mode": True},
                        {"people": [person()], "source_mode": "snapshot"},
                        {"people": {}}, [], {"error": "unavailable"}):
            self.assertIsNone(self.fetch(payload))
        for values in ({"status": "unknown"}, {"since": "21:01"},
                       {"since": "2026-12-05T21:01:04"}, {"since": None},
                       {"duration_seconds": -1}, {"duration_seconds": True},
                       {"duration_seconds": float("nan")}, {"user_id": None}):
            self.assertIsNone(self.fetch({"people": [person(**values)]}))

    def test_unavailable_malformed_and_large_responses_fail_closed(self):
        for response in (Response(b"{}", status=503), Response(b"not JSON"),
                         Response(b"{}", **{"Content-Length": str(feed.MAX_BYTES + 1)}),
                         Response(b"{}", **{"Content-Encoding": "gzip"}),
                         Response(b"x" * (feed.MAX_BYTES + 1))):
            self.assertIsNone(self.fetch(response=response))
        with patch.object(feed, "build_opener", side_effect=OSError("offline")):
            self.assertIsNone(feed.read_person("ODOL-EXAMPLE-789"))

    def test_response_and_redirect_cannot_switch_origin_or_endpoint(self):
        handler = feed._SameStatusRedirect()
        request = Request(feed.STATUS_URL)
        bad = ("http://check-status.jed89.com/api/status", "https://other.invalid/api/status",
               "https://check-status.jed89.com:444/api/status",
               "https://secret@check-status.jed89.com/api/status", "https://check-status.jed89.com/admin")
        for target in bad:
            self.assertIsNone(self.fetch(response=Response(b"{}", url=target)))
            with self.assertRaises(HTTPError):
                handler.redirect_request(request, None, 302, "redirect", {}, target)
        allowed = handler.redirect_request(request, None, 302, "redirect", {}, feed.STATUS_URL + "/")
        self.assertEqual(allowed.full_url, feed.STATUS_URL + "/")

    def test_overall_read_deadline_and_closed_body(self):
        response = Response(b'{"people": []}')
        with patch.object(feed.time, "monotonic", side_effect=(100, 104)):
            self.assertIsNone(self.fetch(response=response))
        self.assertTrue(response.closed)


if __name__ == "__main__":
    unittest.main()
