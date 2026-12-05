# -*- coding: utf-8 -*-
"""User-initiated QR auth and read-only Telegram group list for the admin.

Own fresh StringSession and Windows DPAPI file. No original connector session is
reused. No message sends, joins, read acknowledgements, or employee-reader calls.
"""
import asyncio
from datetime import datetime, timezone
import logging
import queue
import threading
import tkinter as tk
from tkinter import simpledialog

from theme import C
from telegram_admin_credentials import (SessionLease, load_admin_session,
                                        read_api_app, save_admin_session, admin_path,
                                        validate_api_app)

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
        self._api_input = None
        self.api_id = tk.StringVar()
        self.api_hash = tk.StringVar()
        self.status = tk.StringVar(value="กดเชื่อมต่อ แล้วสแกน QR ด้วย Telegram บนมือถือ")
        title = tk.Label(self, text="เชื่อมต่อ Telegram", font=("Leelawadee UI", 20, "bold"),
                         bg=C["panel"], fg=C["gold_light"])
        title.pack(anchor="w", padx=24, pady=(20, 5))
        tk.Label(self, text="ใช้บัญชีที่อยู่ในกลุ่มของพนักงานที่ต้องการจับคู่", font=("Leelawadee UI", 11),
                 bg=C["panel"], fg=C["muted"]).pack(anchor="w", padx=24)
        bottom = tk.Frame(self, bg=C["panel"])
        bottom.pack(side="bottom", fill="x", padx=24, pady=18)
        self.connect_button = self._button(bottom, "เชื่อมต่อ / โหลดกลุ่ม", self.start)
        self.connect_button.pack(side="left")
        self._button(bottom, "ปิด", self.close).pack(side="right")
        self.status_label = tk.Label(self, textvariable=self.status, font=("Leelawadee UI", 11),
                                   fg=C["gold_light"], bg=C["panel"], wraplength=500, justify="left")
        self.status_label.pack(side="bottom", fill="x", padx=24, pady=8)
        self.api_frame = tk.Frame(self, bg=C["panel"])
        tk.Label(self.api_frame, text="เครื่องนี้ยังไม่มี API สำหรับ Telegram\nกรอก API ID / API Hash จาก my.telegram.org/apps",
                 font=("Leelawadee UI", 10), bg=C["panel"], fg=C["muted"], justify="left").grid(
                     row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        for row, (label, variable) in enumerate((("API ID", self.api_id), ("API Hash", self.api_hash)), 1):
            tk.Label(self.api_frame, text=label, bg=C["panel"], fg=C["text"], font=("Leelawadee UI", 10)).grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            tk.Entry(self.api_frame, textvariable=variable, show="*" if row == 2 else "", width=38,
                     bg=C["field"], fg=C["text"], insertbackground=C["gold"], font=("Leelawadee UI", 10)).grid(
                         row=row, column=1, sticky="ew", pady=3)
        self.api_frame.columnconfigure(1, weight=1)
        self.qr_label = tk.Label(self, text="QR จะปรากฏที่นี่เมื่อกดเชื่อมต่อ", font=("Leelawadee UI", 12),
                                 fg=C["muted"], bg=C["field"], width=34, height=16)
        self.qr_label.pack(padx=24, pady=20)
        tk.Label(self, text="มือถือ → Telegram → การตั้งค่า → อุปกรณ์\n→ เชื่อมต่ออุปกรณ์ แล้วสแกน QR\n\nอ่านรายชื่อกลุ่มเท่านั้น ไม่ส่งข้อความเข้ากลุ่ม",
                 font=("Leelawadee UI", 11), fg=C["muted"], bg=C["panel"], justify="left").pack(anchor="w", padx=24)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self._destroyed, add="+")
        self.after(100, self._poll)
        try:
            if admin_path().exists():
                self.after(250, self.start)
        except OSError:
            pass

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

    def start(self):
        if self._closed or self._busy or (self._thread and self._thread.is_alive()):
            return
        self._api_input = None
        if self.api_frame.winfo_manager():
            try:
                self._api_input = validate_api_app(self.api_id.get(), self.api_hash.get())
            except ValueError as error:
                self.status.set(str(error))
                return
            self.api_frame.pack_forget()
        self._busy = True
        self._stop.clear()
        self.connect_button.configure(state="disabled")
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
            if kind == "FloodWaitError":
                seconds = max(1, min(int(getattr(error, "seconds", 60)), 86400))
                self._put("error", f"Telegram ให้รอ {seconds} วินาทีก่อนเชื่อมต่อใหม่")
            elif kind in ("PasswordHashInvalidError", "SessionPasswordNeededError"):
                self._put("error", "รหัสผ่านยืนยันสองขั้นตอนไม่ถูกต้อง กรุณาเชื่อมต่ออีกครั้ง")
            elif kind in ("ApiIdInvalidError", "ApiIdPublishedFloodError"):
                self._put("api_required", "Telegram ไม่รับ API ID / API Hash นี้ กรุณาตรวจค่าจาก my.telegram.org/apps")
            elif kind == "RuntimeError":
                self._put("error", "การเชื่อมต่อแอดมินยังถูกใช้อยู่ กรุณาปิดหน้าต่างเดิมแล้วลองใหม่")
            elif kind == "ValueError":
                self._put("error", "ไม่พบการตั้งค่า API ของ Telegram ในเครื่องนี้ หรือข้อมูลบัญชีที่บันทึกไว้ใช้ไม่ได้")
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
            self._api_input = None
            self._put("done")

    async def _run(self):
        from telethon import errors
        if self._stop.is_set():
            raise asyncio.CancelledError
        entered = getattr(self, "_api_input", None)
        if entered is not None:
            # This form is shown only when app credentials are missing/rejected.
            # Reauthenticate with the replacement app; keep the old protected
            # session on disk until the new authorization actually succeeds.
            api_id, api_hash = entered
            session = ""
        else:
            saved = load_admin_session()
            if saved:
                api_id, api_hash, session = saved["TG_API_ID"], saved["TG_API_HASH"], saved["TG_SESSION"]
                saved.clear()
            else:
                try:
                    api_id, api_hash = read_api_app()
                except (OSError, ValueError):
                    self._put("api_required")
                    return
                session = ""  # Never import a legacy reader auth session.
        if self._stop.is_set():
            raise asyncio.CancelledError
        # QR authorization needs updates from connect time. Calling the public
        # set_receive_updates(True) before login would issue authenticated
        # updates.GetState and fail with AuthKeyUnregisteredError.
        client = _make_client(session, api_id, api_hash, receive_updates=True)
        try:
            await asyncio.wait_for(client.connect(), 25)
            if not await asyncio.wait_for(client.is_user_authorized(), 15):
                authorized = False
                for attempt in range(8):
                    if self._stop.is_set():
                        raise asyncio.CancelledError
                    qr = await asyncio.wait_for(client.qr_login(), 20)
                    self._put("qr", qr.url)
                    try:
                        await qr.wait(timeout=65)
                        authorized = True
                        break
                    except asyncio.TimeoutError:
                        self._put("status", "QR หมดอายุ กำลังสร้าง QR ใหม่…")
                    except errors.SessionPasswordNeededError:
                        self._password_future = asyncio.get_running_loop().create_future()
                        self._put("password")
                        password = await self._password_future
                        self._password_future = None
                        if password is None:
                            raise asyncio.CancelledError
                        try:
                            await asyncio.wait_for(client.sign_in(password=password), 30)
                        finally:
                            password = None
                        authorized = True
                        break
                if not authorized:
                    self._put("error", "หมดเวลารอสแกน QR กรุณากดเชื่อมต่อใหม่")
                    return
                save_admin_session(api_id, api_hash, client.session.save())
            await client.set_receive_updates(False)
            self._put("status", "เข้าสู่ระบบแล้ว กำลังอ่านรายชื่อกลุ่ม…")
            me = await asyncio.wait_for(client.get_me(), 15)
            dialogs = await asyncio.wait_for(client.get_dialogs(limit=MAX_DIALOGS + 1), 60)
            self._put("catalog", group_catalog(dialogs, me))
        finally:
            try:
                disconnect = asyncio.ensure_future(client.disconnect())
                completed, _remaining = await asyncio.wait({disconnect}, timeout=15)
                for task in completed:
                    if not task.cancelled():
                        task.exception()
            except (Exception, asyncio.CancelledError):
                pass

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
            elif kind == "api_required":
                self.api_frame.pack(fill="x", padx=24, pady=(12, 0), before=self.qr_label)
                self.qr_label.configure(image="", text="กรอก API แล้วกดเชื่อมต่อเพื่อแสดง QR", width=34, height=8)
                self._photo = None
                self.status.set(payload or "กรอกค่าจากบัญชี Telegram ของแอดมิน แล้วกดเชื่อมต่ออีกครั้ง")
            elif kind == "password":
                password = simpledialog.askstring("Telegram ยืนยันสองขั้นตอน", "กรอกรหัสผ่าน Telegram สองขั้นตอน", show="*", parent=self)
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
                self.api_id.set("")
                self.api_hash.set("")
                self.api_frame.pack_forget()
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
