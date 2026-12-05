"""Independent admin session protected by the current Windows user's DPAPI."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from idle_credentials import HEADER, MAX_BYTES, _dpapi, _validate_credentials, load_credentials


def admin_path():
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        raise OSError("Local profile unavailable")
    return Path(base) / "GoldenBell" / "telegram-admin" / "credentials.dpapi"


def validate_api_app(api_id, api_hash):
    """Validate manual app credentials without embedding input in any error."""
    if not isinstance(api_id, str) or not re.fullmatch(r"[0-9]{1,10}", api_id.strip()):
        raise ValueError("API ID ต้องเป็นตัวเลขจาก my.telegram.org/apps")
    value = int(api_id.strip())
    if not 0 < value < 2**31:
        raise ValueError("API ID ไม่ถูกต้อง กรุณาตรวจค่าจาก my.telegram.org/apps")
    if not isinstance(api_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash.strip()):
        raise ValueError("API Hash ต้องมีตัวอักษรและตัวเลขครบ 32 ตัวจาก my.telegram.org/apps")
    return value, api_hash.strip()


def load_admin_session():
    path = admin_path()
    return load_credentials(path) if path.exists() else None


def read_api_app():
    """Read only app credentials from an old connector; NEVER return its session."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        raise OSError("Local profile unavailable")
    directory = Path(base) / "GoldenBell" / "telegram-connectors"
    for path in sorted(directory.glob("*/credentials.dpapi")):
        try:
            document = load_credentials(path)
            result = (document["TG_API_ID"], document["TG_API_HASH"])
            document.clear()  # Existing auth sessions must never enter the admin client.
            return result
        except (OSError, ValueError):
            continue
    raise ValueError("ApiApplicationMissing")


def save_admin_session(api_id, api_hash, session):
    document = _validate_credentials({"schema": 1, "TG_API_ID": api_id, "TG_API_HASH": api_hash,
        "TG_SESSION": session, "created_at": datetime.now(timezone.utc).isoformat()})
    plain = json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    encrypted = HEADER + _dpapi(plain)
    if len(encrypted) > MAX_BYTES:
        raise ValueError("Protected session too large")
    path = admin_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=".session-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(encrypted)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class SessionLease:
    """Cross-process lock for this admin session; never locks the employee account."""
    def __enter__(self):
        import msvcrt
        directory = admin_path().parent
        directory.mkdir(parents=True, exist_ok=True)
        self.stream = (directory / "session.lock").open("a+b")
        self.stream.seek(0, os.SEEK_END)
        if self.stream.tell() == 0:
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.stream.close()
            raise RuntimeError("AdminSessionBusy") from None
        return self

    def __exit__(self, *_args):
        import msvcrt
        try:
            self.stream.seek(0)
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.stream.close()
