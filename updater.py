# -*- coding: utf-8 -*-
"""Local-trial update API: never contacts releases or replaces any executable.

Keep the application-facing API so production update broadcasts can safely be
received by this pilot. Promotion happens separately after the user's trial.
"""
import sys

APP_VERSION = "3.6.17-local2"
GITHUB_REPO = ""
API_LATEST = ""
LOCAL_TRIAL = True
NOTICE = "รุ่นทดลองเฉพาะเครื่องนี้ — ยังไม่เปิดอัปเดตอัตโนมัติ"

# Applications register cleanup hooks here; this pilot never invokes them to
# install an update. Normal explicit app exit still owns its own cleanup.
before_restart = []
restart_failed = []
restart_args = None


class UpdateError(Exception):
    pass


def _run_hooks(hooks):
    for fn in hooks:
        try:
            fn()
        except Exception:
            pass


def parse_version(text):
    parts = []
    for p in str(text).lstrip("vV").split("."):
        num = ""
        for ch in p:
            if not ch.isdigit():
                break
            num += ch
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def current_exe():
    return sys.executable if getattr(sys, "frozen", False) else None


def cleanup_old():
    """Do not delete files beside a production or pilot executable."""


def check_latest(timeout=15):
    return {"tag": APP_VERSION, "version": parse_version(APP_VERSION),
            "assets": {}, "notes": NOTICE, "disabled": True}


def download(asset, dest, progress_cb=None, timeout=30):
    raise UpdateError(NOTICE)


def apply_and_restart(new_path):
    raise UpdateError(NOTICE)


def _preflight(exe):
    raise UpdateError(NOTICE)


def start_update_flow(root, asset_name, status_cb, ask_confirm, show_error,
                      show_info, on_finish=None):
    def inform():
        try:
            status_cb(NOTICE)
            show_info("รุ่นทดลองเฉพาะเครื่องนี้", NOTICE)
        finally:
            if on_finish is not None:
                on_finish()
    root.after(0, inform)


def auto_update(root, asset_name, status_cb, delay_ms=2000):
    """No background thread, recurring task, network or executable mutation."""
    status_cb(NOTICE)


def force_update(root, asset_name, status_cb):
    status_cb(NOTICE)


def watch_for_updates(root, asset_name, status_cb, can_update=None,
                      every_ms=30 * 60 * 1000):
    """The trial never follows or polls the public release channel."""
