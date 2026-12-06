"""No-network broker, protected token and QR lifecycle regressions."""
import asyncio
import ast
import copy
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as S
import unittest
from unittest.mock import Mock, patch

import telegram_admin as ui
import telegram_admin_broker as transport
import telegram_admin_broker_credentials as credentials

ACCOUNT = "broker-" + "a" * 32
TOKEN = "b" * 43
FLOW = "c" * 32
FLOW_TOKEN = "d" * 43
QR = "tg://login?token=" + "e" * 32


def catalog(account=ACCOUNT):
    return {"source": "live", "captured_at": "2026-12-06T00:00:00+00:00", "truncated": False,
            "accounts": [{"id": account, "label": "Admin", "status": "connected"}],
            "groups": [{"id": "-1009", "title": "Group", "account_id": account, "account_label": "Admin"}]}


def complete():
    return {"flow_id": FLOW, "state": "complete", "account_id": ACCOUNT,
            "account_token": TOKEN, "catalog": catalog()}


class FakeBroker:
    def __init__(self):
        self.log = []
        self.results = [{"flow_id": FLOW, "state": "qr", "qr_url": QR}, complete()]
        self.groups_error = self.claim_error = None

    def create_flow(self):
        self.log.append("create")
        return {"flow_id": FLOW, "flow_token": FLOW_TOKEN, "state": "starting"}

    def flow(self, flow_id, token):
        assert (flow_id, token) == (FLOW, FLOW_TOKEN)
        self.log.append("poll")
        return self.results.pop(0)

    def password(self, flow_id, token, password):
        assert (flow_id, token) == (FLOW, FLOW_TOKEN)
        self.log.append("password")
        return {"state": "starting"}

    def cancel(self, flow_id, token):
        assert (flow_id, token) == (FLOW, FLOW_TOKEN)
        self.log.append("cancel")

    def groups(self, account_id, token):
        assert (account_id, token) == (ACCOUNT, TOKEN)
        self.log.append("groups")
        if self.groups_error:
            raise self.groups_error
        return catalog()

    def claim(self, account_id, token):
        assert (account_id, token) == (ACCOUNT, TOKEN)
        self.log.append("claim")
        if self.claim_error:
            raise self.claim_error

    def discard_new_account(self, token):
        assert token == TOKEN
        self.log.append("discard-new")

    def close(self):
        self.log.append("close")


class BrokerUiTests(unittest.TestCase):
    def setUp(self):
        self.broker, self.events = FakeBroker(), []
        self.window = S(_stop=threading.Event(), _put=self.put, _force_new=False, _password_future=None)
        self.answers = ["temporary-password"]
        for name, replacement in (
                ("load_broker_account", Mock(return_value=None)),
                ("load_admin_session", Mock(return_value=None)),
                ("BrokerClient", Mock(return_value=self.broker)),
                ("save_broker_account", Mock(side_effect=lambda *_: self.broker.log.append("save")))):
            patcher = patch.object(ui, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        original_sleep = asyncio.sleep
        async def fast_sleep(_delay):
            await original_sleep(0)
        patcher = patch.object(ui.asyncio, "sleep", fast_sleep)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, *event):
        self.events.append(event)
        if event[0] == "password":
            self.window._password_future.set_result(self.answers.pop(0))

    def run_window(self):
        asyncio.run(ui.AdminTelegram._run(self.window))

    def saved(self):
        ui.load_broker_account.return_value = {"base_url": transport.BROKER_URL,
                                               "account_id": ACCOUNT, "account_token": TOKEN}

    def test_fresh_machine_qr_saves_before_claim_without_local_client_or_api(self):
        with patch.object(ui, "_make_client") as make:
            self.run_window()
        make.assert_not_called()
        self.assertEqual(self.broker.log, ["create", "poll", "poll", "save", "claim", "close"])
        self.assertEqual(self.events[0], ("qr", QR))
        self.assertEqual(self.events[-1], ("catalog", catalog()))
        self.assertNotIn(TOKEN, repr(self.events))

    def test_saved_selected_broker_identity_does_not_revert_to_old_local_account(self):
        self.saved()
        self.run_window()
        ui.load_admin_session.assert_not_called()
        ui.save_broker_account.assert_not_called()
        self.assertEqual(self.broker.log, ["groups", "close"])

    def test_revoked_token_or_telegram_session_reauthenticates_without_api_form(self):
        for code in ("invalid_token", "session_invalid"):
            with self.subTest(code=code):
                self.setUp()
                self.saved()
                self.broker.groups_error = transport.BrokerError(code)
                self.run_window()
                self.assertEqual(self.broker.log, ["groups", "create", "poll", "poll", "save", "claim", "close"])
                ui.load_admin_session.assert_not_called()

    def test_transient_refresh_failure_preserves_account_without_new_login(self):
        self.saved()
        self.broker.groups_error = transport.BrokerError("unavailable")
        with self.assertRaises(transport.BrokerError):
            self.run_window()
        ui.save_broker_account.assert_not_called()
        self.assertEqual(self.broker.log, ["groups", "close"])

    def test_explicit_change_skips_saved_accounts_and_commits_only_completed_new_login(self):
        self.window._force_new = True
        self.run_window()
        ui.load_broker_account.assert_not_called()
        ui.load_admin_session.assert_not_called()
        ui.save_broker_account.assert_called_once_with(ACCOUNT, TOKEN)

    def test_cancel_before_start_has_no_reads_or_requests(self):
        self.window._stop.set()
        with self.assertRaises(asyncio.CancelledError):
            self.run_window()
        ui.load_broker_account.assert_not_called()
        ui.BrokerClient.assert_not_called()

    def test_close_during_qr_cancels_new_flow_without_persisting_or_revoking_old_account(self):
        def close_on_qr(*event):
            if event[0] == "qr":
                self.window._stop.set()
        self.window._put = close_on_qr
        with self.assertRaises(asyncio.CancelledError):
            self.run_window()
        self.assertEqual(self.broker.log, ["create", "poll", "cancel", "close"])
        ui.save_broker_account.assert_not_called()

    def test_two_factor_reprompts_on_new_attempt_without_persisting_password(self):
        self.answers = ["wrong-private-password", "right-private-password"]
        self.broker.results = [
            {"flow_id": FLOW, "state": "password", "password_attempt": 0},
            {"flow_id": FLOW, "state": "starting"},
            {"flow_id": FLOW, "state": "password", "password_attempt": 1, "error": {"code": "invalid_password"}},
            complete()]
        self.run_window()
        self.assertEqual(self.broker.log.count("password"), 2)
        self.assertEqual(sum(e[0] == "password" for e in self.events), 2)
        self.assertIsNone(self.window._password_future)
        self.assertNotIn("private-password", repr(self.events))
        ui.save_broker_account.assert_called_once_with(ACCOUNT, TOKEN)

    def test_cancel_two_factor_cancels_flow(self):
        self.answers = [None]
        self.broker.results = [{"flow_id": FLOW, "state": "password", "password_attempt": 0}]
        with self.assertRaises(asyncio.CancelledError):
            self.run_window()
        self.assertEqual(self.broker.log[-2:], ["cancel", "close"])
        ui.save_broker_account.assert_not_called()

    def test_failed_dpapi_save_discards_only_new_account(self):
        ui.save_broker_account.side_effect = OSError("private-detail")
        with self.assertRaises(OSError):
            self.run_window()
        self.assertEqual(self.broker.log[-3:], ["discard-new", "cancel", "close"])
        self.assertNotIn("claim", self.broker.log)

    def test_claim_timeout_retains_saved_token_for_next_refresh_without_cancelling_account(self):
        self.broker.claim_error = transport.BrokerError("unavailable")
        with self.assertRaises(transport.BrokerError):
            self.run_window()
        ui.save_broker_account.assert_called_once_with(ACCOUNT, TOKEN)
        self.assertEqual(self.broker.log[-3:], ["save", "claim", "close"])

    def test_complete_cannot_cross_account_boundary(self):
        self.broker.results = [{**complete(), "catalog": catalog("broker-" + "f" * 32)}]
        with self.assertRaises(transport.BrokerError):
            self.run_window()
        ui.save_broker_account.assert_not_called()
        self.assertEqual(self.broker.log[-2:], ["cancel", "close"])

    def test_existing_own_local_session_remains_usable_without_upload(self):
        saved = {"TG_API_ID": 12, "TG_API_HASH": "local-only", "TG_SESSION": "old-own-session"}
        ui.load_admin_session.return_value = saved
        async def yes(*_args, **_kw):
            return True
        async def me():
            return S(first_name="Local admin")
        async def dialogs(**_kw):
            return []
        client = S(connect=yes, is_user_authorized=yes, get_me=me, get_dialogs=dialogs, disconnect=yes)
        with patch.object(ui, "_make_client", return_value=client) as make:
            self.run_window()
        make.assert_called_once_with("old-own-session", 12, "local-only", receive_updates=False)
        ui.BrokerClient.assert_not_called()
        self.assertEqual(saved, {})
        self.assertEqual(self.events[-1][0], "catalog")

    def test_ui_starts_automatically_with_no_api_widgets_or_connector_credentials(self):
        source = Path(ui.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AdminTelegram")
        init = next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
        self.assertIn("self.after(250, self.start)", [ast.unparse(n) for n in init.body])
        for removed in ("api_frame", "api_required", "read_api_app", "validate_api_app"):
            self.assertNotIn(removed, source)
        self.assertIn("สแกน QR / เปลี่ยนบัญชี", source)


class BrokerTransportTests(unittest.TestCase):
    def response(self, payload, status=200, path="/v1/account/groups"):
        response = Mock(status_code=status, url=transport.BROKER_URL + path)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.iter_content.return_value = [json.dumps(payload).encode()]
        return response

    def test_tls_origin_and_authorization_are_fixed_and_proxy_redirects_disabled(self):
        with patch.object(transport.requests, "Session") as factory:
            session = factory.return_value
            session.request.return_value = self.response(catalog())
            broker = transport.BrokerClient()
            self.assertEqual(broker.groups(ACCOUNT, TOKEN), catalog())
        self.assertFalse(session.trust_env)
        args, kw = session.request.call_args
        self.assertEqual(args, ("GET", transport.BROKER_URL + "/v1/account/groups"))
        self.assertNotIn(TOKEN, args[1])
        self.assertEqual(kw["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertFalse(kw["allow_redirects"])
        self.assertTrue(kw["verify"])
        self.assertEqual(kw["timeout"], (5, 95))
        with self.assertRaises(transport.BrokerError):
            transport.BrokerClient("https://other.example")

    def test_redirect_oversize_malformed_and_raw_errors_are_not_exposed(self):
        cases = [self.response({}, 302), self.response({"error": {"code": "invalid_token", "message": TOKEN}}, 401)]
        large = self.response({})
        large.iter_content.return_value = [b"x" * (transport.MAX_RESPONSE + 1)]
        cases.append(large)
        invalid = self.response({})
        invalid.iter_content.return_value = [b"not-json-private-secret"]
        cases.append(invalid)
        for response in cases:
            with self.subTest(status=response.status_code), patch.object(transport.requests, "Session") as factory:
                factory.return_value.request.return_value = response
                with self.assertRaises(transport.BrokerError) as raised:
                    transport.BrokerClient().groups(ACCOUNT, TOKEN)
                self.assertNotIn(TOKEN, str(raised.exception))
                self.assertNotIn("private-secret", str(raised.exception))

    def test_catalog_strips_secrets_and_rejects_cross_account_or_wrong_source(self):
        value = catalog()
        value.update(session="private-session", account_token=TOKEN)
        value["groups"][0]["phone"] = "private-phone"
        cleaned = transport.clean_catalog(value, ACCOUNT)
        self.assertEqual(cleaned, catalog())
        for bad in ({**catalog(), "source": "snapshot"}, catalog("broker-" + "f" * 32)):
            with self.assertRaises(transport.BrokerError):
                transport.clean_catalog(bad, ACCOUNT)

    def test_maximum_unicode_catalog_fits_bounded_response(self):
        value = catalog()
        value["accounts"][0]["label"] = "😀" * 120
        value["groups"] = [{"id": str(-1000000 - i), "title": "😀" * 256,
                            "account_id": ACCOUNT, "account_label": "😀" * 120} for i in range(1000)]
        encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.assertGreater(len(encoded), 1024 * 1024)
        self.assertLess(len(encoded), transport.MAX_RESPONSE)
        response = self.response({})
        response.iter_content.return_value = [encoded[i:i + 8192] for i in range(0, len(encoded), 8192)]
        with patch.object(transport.requests, "Session") as factory:
            factory.return_value.request.return_value = response
            result = transport.BrokerClient().groups(ACCOUNT, TOKEN)
        self.assertEqual(len(result["groups"]), 1000)

    def test_qr_urls_and_paths_cannot_be_arbitrary_links(self):
        self.assertTrue(transport.valid_qr_url(QR))
        for value in ("https://other.example", "tg://login?token=x&other=secret", "file:///secret"):
            self.assertFalse(transport.valid_qr_url(value))
        with patch.object(transport.requests, "Session") as factory:
            broker = transport.BrokerClient()
            with self.assertRaises(transport.BrokerError):
                broker.flow("../other", FLOW_TOKEN)
            factory.return_value.request.assert_not_called()

    def test_registry_accepts_opaque_broker_account_without_exposing_token(self):
        from admin_group_registry import accept_catalog
        store = S()
        self.assertTrue(accept_catalog(store, catalog()))
        self.assertEqual(store.accounts[0]["id"], ACCOUNT)
        self.assertEqual(store.catalog[0]["account_id"], ACCOUNT)
        self.assertNotIn(TOKEN, repr(store.__dict__))


class BrokerCredentialTests(unittest.TestCase):
    def test_only_encrypted_opaque_token_is_written_to_separate_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broker-account.dpapi"
            encrypted = []
            def protect(value, **_kw):
                encrypted.append(json.loads(value))
                return b"encrypted"
            with patch.object(credentials, "broker_account_path", return_value=path), patch.object(credentials, "_dpapi", side_effect=protect):
                credentials.save_broker_account(ACCOUNT, TOKEN)
            self.assertEqual(path.read_bytes(), credentials.HEADER + b"encrypted")
            self.assertEqual(set(encrypted[0]), {"schema", "base_url", "account_id", "account_token", "created_at"})
            self.assertNotIn("TG_SESSION", repr(encrypted))
            with patch.object(credentials, "broker_account_path", return_value=path), \
                    patch.object(credentials, "_dpapi", return_value=json.dumps(encrypted[0]).encode()):
                self.assertEqual(credentials.load_broker_account()["account_token"], TOKEN)

    def test_write_failure_preserves_prior_account_and_cleans_only_own_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broker-account.dpapi"
            path.write_bytes(b"old-protected-account")
            with patch.object(credentials, "broker_account_path", return_value=path), \
                    patch.object(credentials, "_dpapi", return_value=b"encrypted"), \
                    patch.object(credentials.os, "replace", side_effect=OSError("write-failed")):
                with self.assertRaises(OSError):
                    credentials.save_broker_account(ACCOUNT, TOKEN)
            self.assertEqual(path.read_bytes(), b"old-protected-account")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_saved_token_cannot_redirect_to_other_host_or_contain_mtproto_credentials(self):
        value = {"schema": 1, "base_url": transport.BROKER_URL, "account_id": ACCOUNT,
                 "account_token": TOKEN, "created_at": "2026-12-06T00:00:00+00:00"}
        for change in ({"base_url": "https://other.example"}, {"TG_SESSION": "private"}, {"account_token": "bad\r\nheader"}):
            with self.assertRaises(ValueError):
                credentials._validate({**value, **change})


if __name__ == "__main__":
    unittest.main()
