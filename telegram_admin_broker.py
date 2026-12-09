"""Pinned HTTPS transport for independent admin QR sessions; never Telegram secrets."""
from datetime import datetime
import json
import re
import time

import requests


BROKER_URL = "https://golden-bell-telegram-admin-production.up.railway.app"
MAX_RESPONSE = 2 * 1024 * 1024  # Up to1,000 Unicode group titles and repeated account labels.
FLOW_STATES = {"starting", "qr", "password", "complete", "error", "cancelled"}


class BrokerError(Exception):
    def __init__(self, code="unavailable"):
        # Never retain raw response, URL parameters, passwords or bearer tokens.
        self.code = code if isinstance(code, str) and code in {
            "invalid_token", "flow_not_found", "flow_expired", "invalid_state",
            "rate_limited", "flood_wait", "invalid_password", "telegram_unavailable",
            "cancelled", "invalid_response", "unavailable", "account_unavailable", "session_invalid",
            "group_unavailable", "evidence_missing", "invalid_request", "service_busy",
        } else "unavailable"
        super().__init__(self.code)


def valid_account_id(value):
    return isinstance(value, str) and re.fullmatch(r"broker-[A-Za-z0-9_-]{16,80}", value) is not None


def valid_token(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{32,512}", value) is not None


def valid_flow_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", value) is not None


def valid_qr_url(value):
    return isinstance(value, str) and re.fullmatch(r"tg://login\?token=[A-Za-z0-9_-]{16,2048}={0,2}", value) is not None


def _text(value, maximum):
    return isinstance(value, str) and 0 < len(value) <= maximum and "\0" not in value


def clean_catalog(payload, account_id):
    """Account-bound metadata only; discard all unexpected response fields."""
    if (not valid_account_id(account_id) or not isinstance(payload, dict)
            or payload.get("source") != "live"):
        raise BrokerError("invalid_response")
    accounts, groups = payload.get("accounts"), payload.get("groups")
    if (not isinstance(accounts, list) or len(accounts) != 1
            or not isinstance(accounts[0], dict) or accounts[0].get("id") != account_id
            or not _text(accounts[0].get("label"), 120)
            or not isinstance(groups, list) or len(groups) > 1000):
        raise BrokerError("invalid_response")
    captured = payload.get("captured_at")
    try:
        if not _text(captured, 80):
            raise ValueError
        stamp = datetime.fromisoformat(captured.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError
    except (ValueError, TypeError):
        raise BrokerError("invalid_response") from None
    label = accounts[0]["label"]
    result, seen = [], set()
    for group in groups:
        if (not isinstance(group, dict) or group.get("account_id") != account_id
                or not isinstance(group.get("id"), str)
                or re.fullmatch(r"-?[0-9]{1,24}", group["id"]) is None
                or not _text(group.get("title"), 256)):
            raise BrokerError("invalid_response")
        if group["id"] in seen:
            continue
        seen.add(group["id"])
        result.append({"id": group["id"], "title": group["title"],
                       "account_id": account_id, "account_label": label})
    return {"source": "live", "captured_at": captured,
            "truncated": payload.get("truncated") is True,
            "accounts": [{"id": account_id, "label": label, "status": "connected"}],
            "groups": result}


class BrokerClient:
    def __init__(self, base_url=BROKER_URL):
        if base_url != BROKER_URL:
            raise BrokerError("invalid_response")
        self.base_url = BROKER_URL
        self.session = requests.Session()
        self.session.trust_env = False

    def close(self):
        self.session.close()

    def _request(self, method, path, token=None, body=None, catalog=False, person=False):
        if token is not None and not valid_token(token):
            raise BrokerError("invalid_token")
        headers = {"Accept": "application/json", "Cache-Control": "no-store",
                   "User-Agent": "GoldenBellAdmin"}
        if token:
            headers["Authorization"] = "Bearer " + token
        started = time.monotonic()
        read_timeout = 120 if person else (95 if catalog else 15)
        total_timeout = 130 if person else (105 if catalog else 25)
        try:
            with self.session.request(method, self.base_url + path, json=body, headers=headers,
                                      timeout=(5, read_timeout), allow_redirects=False,
                                      verify=True, stream=True) as response:
                if response.url != self.base_url + path or 300 <= response.status_code < 400:
                    raise BrokerError("invalid_response")
                data = bytearray()
                for chunk in response.iter_content(8192):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE or time.monotonic() - started > total_timeout:
                        raise BrokerError("invalid_response")
                value = json.loads(data.decode("utf-8"))
                if not isinstance(value, dict):
                    raise BrokerError("invalid_response")
                if response.status_code >= 400:
                    error = value.get("error")
                    code = error.get("code") if isinstance(error, dict) else "unavailable"
                    raise BrokerError(code)
                if not 200 <= response.status_code < 300:
                    raise BrokerError("invalid_response")
                return value
        except BrokerError:
            raise
        except (requests.RequestException, ValueError, UnicodeError, RecursionError, OSError):
            raise BrokerError("unavailable") from None

    def create_flow(self):
        value = self._request("POST", "/v1/flows", body={"device_name": "Golden Bell admin"})
        if not valid_flow_id(value.get("flow_id")) or not valid_token(value.get("flow_token")):
            raise BrokerError("invalid_response")
        return value

    def flow(self, flow_id, flow_token):
        if not valid_flow_id(flow_id):
            raise BrokerError("invalid_response")
        value = self._request("GET", "/v1/flows/" + flow_id, token=flow_token)
        if value.get("flow_id") != flow_id or value.get("state") not in FLOW_STATES:
            raise BrokerError("invalid_response")
        if value["state"] == "qr" and not valid_qr_url(value.get("qr_url")):
            raise BrokerError("invalid_response")
        return value

    def password(self, flow_id, flow_token, password):
        if not valid_flow_id(flow_id) or not isinstance(password, str) or not 0 < len(password) <= 256:
            raise BrokerError("invalid_password")
        return self._request("POST", "/v1/flows/" + flow_id + "/password", token=flow_token,
                             body={"password": password})

    def cancel(self, flow_id, flow_token):
        if not valid_flow_id(flow_id):
            raise BrokerError("invalid_response")
        return self._request("DELETE", "/v1/flows/" + flow_id, token=flow_token)

    def groups(self, account_id, account_token):
        value = self._request("GET", "/v1/account/groups", token=account_token, catalog=True)
        return clean_catalog(value, account_id)

    def claim(self, account_id, account_token):
        result = self._request("POST", "/v1/account/claim", token=account_token, body={})
        if result.get("claimed") is not True or result.get("account_id") != account_id:
            raise BrokerError("invalid_response")

    def inspect_person(self, account_token, employee_name, groups):
        return self._request("POST", "/v1/account/inspect-person", token=account_token,
                             body={"employee_name": employee_name, "groups": groups}, person=True)

    def binding_grant(self, account_token, employee_name, groups, telegram_user_id):
        result = self._request("POST", "/v1/account/binding-grants", token=account_token,
                               body={"employee_name": employee_name, "groups": groups,
                                     "telegram_user_id": telegram_user_id}, person=True)
        if (not isinstance(result.get("grant_id"), str)
                or re.fullmatch(r"[0-9a-f]{32}", result["grant_id"]) is None
                or not isinstance(result.get("grant_token"), str)
                or re.fullmatch(r"[A-Za-z0-9_-]{43}", result["grant_token"]) is None):
            raise BrokerError("invalid_response")
        try:
            expires = datetime.fromisoformat(result["expires_at"].replace("Z", "+00:00"))
            if expires.tzinfo is None or expires.utcoffset() is None:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise BrokerError("invalid_response") from None
        return {key: result[key] for key in ("grant_id", "grant_token", "expires_at")}

    def discard_new_account(self, account_token):
        # Only used if a newly completed login cannot be stored locally.
        return self._request("DELETE", "/v1/account", token=account_token)
