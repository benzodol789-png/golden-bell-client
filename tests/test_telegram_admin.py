"""No-network regression checks for independent admin Telegram authentication."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

import telegram_admin as admin
import telegram_admin_credentials as credentials


class PasswordNeeded(Exception):
    pass


class FakeClient:
    def __init__(self):
        self.log = []
        self.authorized = False
        self.session = S(save=lambda: "fresh-admin-session")

    async def connect(self):
        self.log.append("connect")

    async def is_user_authorized(self):
        return self.authorized

    async def set_receive_updates(self, value):
        # Telethon 1.45 calls updates.GetStateRequest on True. An unauthenticated
        # fresh QR session cannot make that call: enable updates in constructor.
        if value and not self.authorized:
            raise RuntimeError("AuthKeyUnregisteredError")
        self.log.append(("updates", value))

    async def qr_login(self):
        async def wait(timeout):
            self.log.append("authenticated")
            self.authorized = True
        return S(url="memory-only-token", wait=wait)

    async def get_me(self):
        return S(first_name="Admin", phone="do-not-expose")

    async def get_dialogs(self, limit):
        self.log.append(("dialogs", limit))
        return [S(id=-1009, title="Group", is_group=True, entity=S())]

    async def disconnect(self):
        self.log.append("disconnect")


class AdminTelegramIsolationTests(unittest.TestCase):
    def setUp(self):
        self.fake_telethon = patch.dict(sys.modules, {"telethon": S(errors=S(SessionPasswordNeededError=PasswordNeeded))})
        self.fake_telethon.start()
        self.addCleanup(self.fake_telethon.stop)

    def test_old_connector_returns_only_api_application_not_session(self):
        old = {"TG_API_ID": 12, "TG_API_HASH": "app-hash", "TG_SESSION": "OLD-READER-SESSION"}
        with patch.object(Path, "glob", return_value=[Path("old-connector.dpapi")]), \
                patch.object(credentials, "load_credentials", return_value=old):
            self.assertEqual(credentials.read_api_app(), (12, "app-hash"))
        self.assertEqual(old, {}, "Old auth session must be discarded after app credential extraction")




    def test_catalog_only_contains_current_groups_and_minimal_metadata(self):
        group = S(id=-1001, title="Group", is_group=True, entity=S())
        dialogs = [S(id=1, title="Private", is_group=False, entity=S()), group, group,
                   S(id=-1002, title="Channel", is_group=True, entity=S(broadcast=True)),
                   S(id=-1003, title="Left", is_group=True, entity=S(left=True)),
                   S(id=-1004, title="Deleted", is_group=True, entity=S(deactivated=True))]
        result = admin.group_catalog(dialogs, S(first_name="Admin", phone="private-phone", session="private-session"))
        self.assertEqual([g["id"] for g in result["groups"]], ["-1001"])
        self.assertEqual(set(result["groups"][0]), {"id", "title", "account_id", "account_label"})
        self.assertNotIn("private-phone", repr(result))
        self.assertNotIn("private-session", repr(result))

    def test_lease_creation_errors_release_lock_emit_done_and_redact_details(self):
        for error in (OSError("private-secret"), ValueError("private-secret")):
            with self.subTest(error=type(error).__name__):
                events = []
                lock = threading.Lock()
                window = S(_stop=threading.Event(), _loop=None, _task=None, _put=lambda *event: events.append(event))
                with patch.object(admin, "_worker_lock", lock), patch.object(admin, "SessionLease", side_effect=error):
                    admin.AdminTelegram._worker(window)
                self.assertFalse(lock.locked())
                self.assertEqual(events[-1], ("done",))
                self.assertNotIn("private-secret", repr(events))

    def test_saved_session_writes_only_protected_bytes_to_own_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "admin" / "credentials.dpapi"
            with patch.object(credentials, "admin_path", return_value=path), \
                    patch.object(credentials, "_dpapi", return_value=b"encrypted-data"):
                credentials.save_admin_session(12, "0" * 32, "fresh-admin-session")
            self.assertEqual(path.read_bytes(), credentials.HEADER + b"encrypted-data")
            self.assertNotIn(b"fresh-admin-session", path.read_bytes())
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_production_session_path_is_separate_from_trial_and_reader(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(Path("profile"))}):
            path = credentials.admin_path()
        self.assertEqual(path, Path("profile") / "GoldenBell" / "telegram-admin" / "credentials.dpapi")
        self.assertNotIn("GoldenBellLocalTrial", str(path))
        self.assertNotIn("telegram-connectors", str(path))

    def test_manual_api_validation_does_not_include_secret_input_in_errors(self):
        secret = "private-api-contents"
        for api_id, api_hash in ((secret, "0" * 32), ("0", secret), ("2147483648", secret),
                                 ("12", secret), ("12", "G" * 32), (True, "0" * 32)):
            with self.subTest(api_id_type=type(api_id).__name__):
                with self.assertRaises(ValueError) as raised:
                    credentials.validate_api_app(api_id, api_hash)
                self.assertNotIn(secret, str(raised.exception))
        self.assertEqual(credentials.validate_api_app(" 12 ", "A" * 32), (12, "A" * 32))






if __name__ == "__main__":
    unittest.main()
