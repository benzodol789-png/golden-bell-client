# -*- coding: utf-8 -*-
"""User-initiated QR auth and read-only Telegram group list for the admin.

New logins use the central QR broker with an independent session per admin.
Existing local admin sessions remain usable. Original reader sessions are never
imported or uploaded. No message sends, joins, or employee-reader calls.
"""
import asyncio
from datetime import datetime, timezone
import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import simpledialog

from theme import C
from telegram_admin_credentials import SessionLease, load_admin_session
from telegram_admin_broker import (BrokerClient, BrokerError, clean_catalog,
                                   valid_account_id, valid_token)
from telegram_admin_broker_credentials import load_broker_account, save_broker_account

MAX_DIALOGS = 1000
_windows = {}
_worker_lock = threading.Lock()
_failed_leases = []  # Retain OS lock after failed teardown; app restart releases it.


def group_catalog(dialogs, user):
    """Return metadata only; never expose messages, phone numbers or session data."""
    label = " ".join(str(value).strip() for value in
                     (getattr(user, "first_name", "") or "", getattr(user, "last_name", "") or "") if str(value).strip())
    label = label[:120] or "บัญชีแอดมิน Telegram"
    groups = []
    seen = set()
    for dialog in dialogs[:MAX_DIALOGS]:
        entity = getattr(dialog, "entity", None)
        if not getattr(dialog, "is_group", False) or getattr(entity, "broadcast", False):
            continue
        if getattr(entity, "left", False) or getattr(entity, "deactivated", False):
            continue
        gid = str(dialog.id)
        if gid in seen:
            continue
        seen.add(gid)
        groups.append({"id": gid, "title": str(dialog.title or "กลุ่มไม่มีชื่อ")[:256],
                       "account_id": "trial_admin", "account_label": label})
    groups.sort(key=lambda item: item["title"].casefold())
    return {"captured_at": datetime.now(timezone.utc).isoformat(), "source": "live",
            "truncated": len(dialogs) > MAX_DIALOGS,
            "accounts": [{"id": "trial_admin", "label": label, "status": "connected"}],
            "groups": groups}


def _make_client(session, api_id, api_hash, receive_updates):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    logger = logging.getLogger("golden_bell_admin.telegram")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return TelegramClient(StringSession(session or ""), api_id, api_hash,
                          device_model="Golden Bell admin", app_version="admin-group-settings",
                          receive_updates=receive_updates, catch_up=False, connection_retries=1,
                          request_retries=1, auto_reconnect=False, flood_sleep_threshold=0,
                          timeout=15, base_logger=logger)


def open_connection(root, on_catalog):
    """Open the actual connection window. All on_catalog callbacks run on Tk."""
    owner = root._root()
    existing = _windows.get(owner)
    if existing is not None and existing.winfo_exists():
        existing.add_callback(on_catalog)
        existing.lift()
        return existing
    window = AdminTelegram(root, on_catalog)
    _windows[owner] = window
    return window


class AdminTelegram(tk.Toplevel):
    def __init__(self, root, on_catalog):
        super().__init__(root)
        self.title("เชื่อม Telegram เพื่อเลือกกลุ่ม")
        self.configure(bg=C["panel"])
        self.geometry(f"560x690+{root.winfo_rootx()+70}+{max(20,root.winfo_rooty()+20)}")
        self.minsize(500, 630)
        self.transient(root.winfo_toplevel())
        self._callbacks = [on_catalog]
        self._events = queue.Queue(maxsize=30)
        self._closed = False
        self._thread = None
        self._loop = None
        self._task = None
        self._password_future = None
        self._stop = threading.Event()
        self._photo = None
        self._last_catalog = None
        self._busy = False
        self._force_new = False
        self.status = tk.StringVar(value="กำลังเตรียมการเชื่อมต่อ Telegram…")
        title = tk.Label(self, text="เชื่อมต่อ Telegram", font=("Leelawadee UI", 20, "bold"),
                         bg=C["panel"], fg=C["gold_light"])
        title.pack(anchor="w", padx=24, pady=(20, 5))
        tk.Label(self, text="ใช้บัญชีที่อยู่ในกลุ่มของพนักงานที่ต้องการจับคู่", font=("Leelawadee UI", 11),
                 bg=C["panel"], fg=C["muted"]).pack(anchor="w", padx=24)
        bottom = tk.Frame(self, bg=C["panel"])
        bottom.pack(side="bottom", fill="x", padx=24, pady=18)
        self.connect_button = self._button(bottom, "โหลดกลุ่ม / ลองใหม่", self.start)
        self.connect_button.pack(side="left")
        self._button(bottom, "ปิด", self.close).pack(side="right")
        self.account_button = self._button(self, "สแกน QR / เปลี่ยนบัญชี", lambda: self.start(force_new=True))
        self.account_button.pack(side="bottom", anchor="w", padx=24, pady=(0, 5))
        self.status_label = tk.Label(self, textvariable=self.status, font=("Leelawadee UI", 11),
                                   fg=C["gold_light"], bg=C["panel"], wraplength=500, justify="left")
        self.status_label.pack(side="bottom", fill="x", padx=24, pady=8)
        self.qr_label = tk.Label(self, text="กำลังเตรียม QR…", font=("Leelawadee UI", 12),
                                 fg=C["muted"], bg=C["field"], width=34, height=16)
        self.qr_label.pack(padx=24, pady=20)
        tk.Label(self, text="มือถือ → Telegram → การตั้งค่า → อุปกรณ์\n→ เชื่อมต่ออุปกรณ์ แล้วสแกน QR\n\nอ่านรายชื่อกลุ่มเท่านั้น ไม่ส่งข้อความเข้ากลุ่ม",
                 font=("Leelawadee UI", 11), fg=C["muted"], bg=C["panel"], justify="left").pack(anchor="w", padx=24)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self._destroyed, add="+")
        self.after(100, self._poll)
        self.after(250, self.start)

    def _button(self, parent, text, command):
        return tk.Button(parent, text=text, command=command, font=("Leelawadee UI", 10, "bold"),
                         bg=C["blue"], fg=C["text"], activebackground=C["blue_hover"],
                         activeforeground=C["text"], relief="flat", padx=14, pady=9, cursor="hand2")

    def add_callback(self, callback):
        if callback not in self._callbacks:
            self._callbacks.append(callback)
        if self._last_catalog is not None:
            try:
                callback(self._last_catalog)
            except (tk.TclError, RuntimeError):
                pass

    def start(self, force_new=False):
        if self._closed or self._busy or (self._thread and self._thread.is_alive()):
            return
        self._force_new = bool(force_new)
        self._busy = True
        self._stop.clear()
        self.connect_button.configure(state="disabled")
        self.account_button.configure(state="disabled")
        self._photo = None
        self.qr_label.configure(image="", text="กำลังเชื่อมต่อ…", width=34, height=16)
        self.status.set("กำลังเชื่อมต่อ Telegram…")
        self._thread = threading.Thread(target=self._worker, daemon=True, name="admin-telegram-groups")
        self._thread.start()

    def _put(self, kind, payload=None):
        if self._stop.is_set() and kind != "done":
            return
        try:
            self._events.put_nowait((kind, payload))
        except queue.Full:
            self._stop.set()

    def _worker(self):
        if not _worker_lock.acquire(blocking=False):
            self._put("error", "มีการเชื่อมต่อแอดมินอยู่แล้ว กรุณารอสักครู่แล้วลองใหม่")
            self._put("done")
            return
        lease = None
        leased = False
        try:
            if self._stop.is_set():
                raise asyncio.CancelledError
            lease = SessionLease()
            lease.__enter__()
            leased = True
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._task = self._loop.create_task(self._run())
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except Exception as error:
            kind = type(error).__name__
            if isinstance(error, BrokerError):
                messages = {
                    "invalid_token": "การเชื่อมต่อหมดอายุ กดสแกน QR / เปลี่ยนบัญชีเพื่อเชื่อมต่อใหม่",
                    "flow_not_found": "QR นี้ใช้ไม่ได้แล้ว กดสแกน QR เพื่อเริ่มใหม่",
                    "flow_expired": "หมดเวลารอสแกน QR กดสแกน QR เพื่อเริ่มใหม่",
                    "rate_limited": "มีการเชื่อมต่อหลายครั้ง กรุณารอสักครู่แล้วลองใหม่",
                    "flood_wait": "Telegram ให้รอก่อนเชื่อมต่อใหม่ กรุณาลองอีกครั้งภายหลัง",
                    "invalid_password": "รหัสผ่านยืนยันสองขั้นตอนไม่ถูกต้อง กรุณาเชื่อมต่ออีกครั้ง",
                    "cancelled": "ยกเลิกการเชื่อมต่อแล้ว กดสแกน QR เพื่อเริ่มใหม่",
                }
                self._put("error", messages.get(error.code, "เชื่อมต่อ Telegram ไม่สำเร็จ ตรวจเครือข่ายแล้วกดลองใหม่"))
            elif kind == "FloodWaitError":
                seconds = max(1, min(int(getattr(error, "seconds", 60)), 86400))
                self._put("error", f"Telegram ให้รอ {seconds} วินาทีก่อนเชื่อมต่อใหม่")
            elif kind in ("PasswordHashInvalidError", "SessionPasswordNeededError"):
                self._put("error", "รหัสผ่านยืนยันสองขั้นตอนไม่ถูกต้อง กรุณาเชื่อมต่ออีกครั้ง")
            elif kind == "RuntimeError":
                self._put("error", "การเชื่อมต่อแอดมินยังถูกใช้อยู่ กรุณาปิดหน้าต่างเดิมแล้วลองใหม่")
            elif kind == "ValueError":
                self._put("error", "ข้อมูลการเชื่อมต่อที่บันทึกไว้ใช้ไม่ได้ กดสแกน QR / เปลี่ยนบัญชีเพื่อเชื่อมต่อใหม่")
            else:
                self._put("error", "เชื่อมต่อ Telegram ไม่สำเร็จ ตรวจเครือข่ายแล้วกดเชื่อมต่ออีกครั้ง")
        finally:
            loop = self._loop
            clean = True
            try:
                if loop is not None:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        completed, remaining = loop.run_until_complete(asyncio.wait(pending, timeout=5))
                        clean = not remaining
                        for task in completed:
                            if not task.cancelled():
                                task.exception()
            except BaseException:
                clean = False
            finally:
                if loop is not None:
                    try:
                        loop.close()
                    except Exception:
                        clean = False
            self._loop = None
            self._task = None
            if clean and leased:
                try:
                    lease.__exit__(None, None, None)
                except Exception:
                    clean = False
            if clean:
                _worker_lock.release()
            else:
                if leased:
                    _failed_leases.append(lease)
                self._put("error", "ปิดการเชื่อมต่อไม่สำเร็จ กรุณาปิดตัวแอดมินแล้วเปิดใหม่")
            self._put("done")

    async def _run(self):
        if self._stop.is_set():
            raise asyncio.CancelledError
        if not getattr(self, "_force_new", False):
            try:
                broker_account = load_broker_account()
            except (OSError, ValueError):
                # A selected broker identity must not silently become an older
                # local account when its protected file is unavailable.
                return await AdminTelegram._run_broker(self)
            if broker_account:
                return await AdminTelegram._run_broker(self, broker_account)
            try:
                saved = load_admin_session()
            except (OSError, ValueError):
                saved = None
            if saved and await AdminTelegram._run_local(self, saved):
                return
        await AdminTelegram._run_broker(self)

    async def _run_local(self, saved):
        """Read groups from an existing own local session; new auth is broker-only."""
        api_id, api_hash, session = saved["TG_API_ID"], saved["TG_API_HASH"], saved["TG_SESSION"]
        saved.clear()
        if self._stop.is_set():
            raise asyncio.CancelledError
        client = _make_client(session, api_id, api_hash, receive_updates=False)
        try:
            await asyncio.wait_for(client.connect(), 25)
            if not await asyncio.wait_for(client.is_user_authorized(), 15):
                return False
            self._put("status", "เข้าสู่ระบบแล้ว กำลังอ่านรายชื่อกลุ่ม…")
            me = await asyncio.wait_for(client.get_me(), 15)
            dialogs = await asyncio.wait_for(client.get_dialogs(limit=MAX_DIALOGS + 1), 60)
            if self._stop.is_set():
                raise asyncio.CancelledError
            self._put("catalog", group_catalog(dialogs, me))
            return True
        except Exception as error:
            if type(error).__name__ in {"AuthKeyUnregisteredError", "SessionRevokedError", "AuthKeyDuplicatedError",
                                        "ApiIdInvalidError", "ApiIdPublishedFloodError"}:
                return False
            raise
        finally:
            try:
                disconnect = asyncio.ensure_future(client.disconnect())
                completed, _remaining = await asyncio.wait({disconnect}, timeout=15)
                for task in completed:
                    if not task.cancelled():
                        task.exception()
            except (Exception, asyncio.CancelledError):
                pass

    async def _run_broker(self, saved=None):
        broker = BrokerClient(saved["base_url"]) if saved else BrokerClient()
        flow_id = flow_token = None
        persisted = False
        try:
            if saved:
                self._put("status", "กำลังอ่านรายชื่อกลุ่มล่าสุด…")
                try:
                    catalog = broker.groups(saved["account_id"], saved["account_token"])
                    if self._stop.is_set():
                        raise asyncio.CancelledError
                    self._put("catalog", catalog)
                    return
                except BrokerError as error:
                    if error.code not in {"invalid_token", "account_unavailable", "session_invalid"}:
                        raise
                    self._put("status", "การเชื่อมต่อหมดอายุ กำลังสร้าง QR ใหม่…")
            if self._stop.is_set():
                raise asyncio.CancelledError
            flow = broker.create_flow()
            flow_id, flow_token = flow["flow_id"], flow["flow_token"]
            until = time.monotonic() + 600
            last_qr = last_password = None
            while time.monotonic() < until:
                if self._stop.is_set():
                    raise asyncio.CancelledError
                result = broker.flow(flow_id, flow_token)
                if self._stop.is_set():
                    raise asyncio.CancelledError
                state = result["state"]
                if state == "qr" and result["qr_url"] != last_qr:
                    last_qr = result["qr_url"]
                    self._put("qr", last_qr)
                elif state == "password":
                    error = result.get("error") or {}
                    attempt = (result.get("password_attempt", 0), error.get("code"))
                    if attempt != last_password:
                        last_password = attempt
                        self._password_future = asyncio.get_running_loop().create_future()
                        self._put("password", "รหัสผ่านไม่ถูกต้อง กรุณาลองอีกครั้ง" if error.get("code") == "invalid_password" else None)
                        password = None
                        try:
                            password = await asyncio.wait_for(self._password_future, max(.1, until - time.monotonic()))
                            if password is None or self._stop.is_set():
                                raise asyncio.CancelledError
                            broker.password(flow_id, flow_token, password)
                        finally:
                            password = None
                            self._password_future = None
                elif state == "complete":
                    account_id, token = result.get("account_id"), result.get("account_token")
                    if not valid_account_id(account_id) or not valid_token(token):
                        raise BrokerError("invalid_response")
                    catalog = clean_catalog(result.get("catalog"), account_id)
                    try:
                        save_broker_account(account_id, token)
                    except (OSError, ValueError):
                        try:
                            broker.discard_new_account(token)
                        except BrokerError:
                            pass
                        raise
                    persisted = True
                    broker.claim(account_id, token)
                    if not self._stop.is_set():
                        self._put("catalog", catalog)
                    return
                elif state in {"error", "cancelled"}:
                    error = result.get("error") or {}
                    raise BrokerError("cancelled" if state == "cancelled" else error.get("code"))
                await asyncio.sleep(.75)
            raise BrokerError("flow_expired")
        finally:
            # Only cancel the pending login, never an existing chosen account.
            # Once DPAPI succeeds, retain the token even if claim/refresh times out.
            if flow_id and not persisted:
                try:
                    broker.cancel(flow_id, flow_token)
                except BrokerError:
                    pass
            broker.close()

    def _poll(self):
        if self._closed:
            return
        for _ in range(30):
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind in ("status", "error"):
                self.status.set(payload)
                if kind == "error":
                    self.qr_label.configure(image="", text="เชื่อมต่อไม่สำเร็จ", width=34, height=16)
                    self._photo = None
            elif kind == "qr":
                try:
                    import qrcode
                    from PIL import ImageTk
                    qr = qrcode.QRCode(box_size=6, border=4)
                    qr.add_data(payload)
                    qr.make(fit=True)
                    self._photo = ImageTk.PhotoImage(qr.make_image(fill_color="black", back_color="white").convert("RGB"), master=self)
                    self.qr_label.configure(image=self._photo, text="", width=0, height=0)
                    self.status.set("สแกน QR ด้วย Telegram บนมือถือ แล้วกดยืนยันบนมือถือ")
                except Exception:
                    self.status.set("ไม่สามารถแสดง QR ได้ กรุณาตรวจส่วนประกอบโปรแกรม")
                    self._cancel_worker()
            elif kind == "password":
                password = simpledialog.askstring("Telegram ยืนยันสองขั้นตอน", payload or "กรอกรหัสผ่าน Telegram สองขั้นตอน", show="*", parent=self)
                if self._closed:
                    return
                loop = self._loop
                future = self._password_future
                if loop is not None and future is not None and not loop.is_closed():
                    def complete(value=password, pending=future):
                        if not pending.done():
                            pending.set_result(value)
                    try:
                        loop.call_soon_threadsafe(complete)
                    except RuntimeError:
                        pass
                password = None
            elif kind == "catalog":
                self._last_catalog = payload
                self.qr_label.configure(image="", text=f"เชื่อมต่อสำเร็จ\nพบ {len(payload['groups'])} กลุ่ม", width=34, height=16)
                self._photo = None
                note = " (แสดงเฉพาะ 1,000 รายการแรก)" if payload.get("truncated") else ""
                self.status.set("โหลดกลุ่มล่าสุดแล้ว ปิดหน้านี้เพื่อเลือกกลุ่มให้พนักงาน" + note)
                for callback in tuple(self._callbacks):
                    try:
                        callback(payload)
                    except (tk.TclError, RuntimeError):
                        pass
            elif kind == "done":
                self._busy = False
                self.connect_button.configure(state="normal")
                self.account_button.configure(state="normal")
        if not self._closed:
            self.after(100, self._poll)

    def _cancel_worker(self):
        self._stop.set()
        loop, task = self._loop, self._task
        if loop is not None and task is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass

    def _destroyed(self, event):
        if event.widget is self:
            self._closed = True
            self._cancel_worker()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._cancel_worker()
        self.destroy()
