"""Current-user DPAPI storage for an opaque broker account token, not Telegram auth."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from idle_credentials import _dpapi
from telegram_admin_broker import BROKER_URL, valid_account_id, valid_token

HEADER = b"GOLDENBELL-ADMIN-BROKER-DPAPI-1\0"
MAX_BYTES = 16 * 1024


def broker_account_path():
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        raise OSError("Local profile unavailable")
    return Path(base) / "GoldenBell" / "telegram-admin" / "broker-account.dpapi"


def _validate(value):
    if (not isinstance(value, dict)
            or set(value) != {"schema", "base_url", "account_id", "account_token", "created_at"}
            or type(value.get("schema")) is not int or value["schema"] != 1
            or value["base_url"] != BROKER_URL or not valid_account_id(value["account_id"])
            or not valid_token(value["account_token"])):
        raise ValueError("Invalid protected broker account")
    try:
        stamp = datetime.fromisoformat(value["created_at"])
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Invalid protected broker account") from None
    return dict(value)


def load_broker_account():
    path = broker_account_path()
    if not path.exists():
        return None
    with path.open("rb") as stream:
        encrypted = stream.read(MAX_BYTES + 1)
    if len(encrypted) > MAX_BYTES or not encrypted.startswith(HEADER):
        raise ValueError("Invalid protected broker account")
    plain = _dpapi(encrypted[len(HEADER):], decrypt=True)
    try:
        if not isinstance(plain, bytes) or len(plain) > MAX_BYTES:
            raise ValueError
        return _validate(json.loads(plain.decode("utf-8")))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid protected broker account") from None


def save_broker_account(account_id, account_token):
    value = _validate({"schema": 1, "base_url": BROKER_URL, "account_id": account_id,
                       "account_token": account_token, "created_at": datetime.now(timezone.utc).isoformat()})
    plain = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    encrypted = HEADER + _dpapi(plain)
    if len(encrypted) > MAX_BYTES:
        raise ValueError("Protected broker account too large")
    path = broker_account_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=".broker-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(encrypted)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
