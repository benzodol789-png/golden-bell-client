# -*- coding: utf-8 -*-
"""Person-specific group editor; activation always requires a server ACK."""
import copy
from datetime import datetime, timedelta, timezone
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from admin_account_picker import AccountPicker, name_hit
from admin_groups_store import DEPARTMENTS
from theme import C
from person_source_api import MAX_ACCOUNTS, PersonSourceError, account_rows, resolved_person

PURPOSES = {"attendance": "เช็คชื่อรอบ 1–3", "activity": "กิจกรรม / กลับที่นั่ง"}
ALL_PURPOSES = ("attendance", "activity", "idle")
FONT = ("Leelawadee UI", 11)
SMALL = ("Leelawadee UI", 10)
_windows = {}
_stores = {}
_latest_catalogs = {}


def get_shared_store(root):
    app_root = root._root()
    if app_root not in _stores:
        from admin_groups_store import PreviewStore
        _stores[app_root] = PreviewStore()
    return _stores[app_root]


def refresh_registered_windows(store):
    for manager in tuple(_windows.values()):
        if manager.winfo_exists() and manager.store is store:
            for callback in tuple(manager._catalog_listeners):
                callback()


def refresh_department_choices(store):
    """Show newly added or removed departments in already open person windows."""
    for manager in tuple(_windows.values()):
        if manager.winfo_exists() and manager.store is store:
            manager.department_combo.configure(values=store.departments())


def remember_telegram_catalog(root, payload):
    """A login from the lobby supplies the same group list to later person windows."""
    if not isinstance(payload, dict):
        return
    from admin_group_registry import accept_catalog
    store = get_shared_store(root)
    if accept_catalog(store, payload):
        try:
            if store.sync_group_titles():
                refresh_registered_windows(store)
        except Exception:
            pass  # A rename refresh must never break the login that supplied it.


def open_manager(root, admin_name="", store=None, person=None, can_save=None, source_api=None, room_people=dict):
    target = copy.deepcopy(person) if person else None
    if not isinstance(target, dict) or not target.get("name") or not target.get("identity"):
        raise ValueError("กรุณาเลือกพนักงานจากรายชื่อในห้องอีกครั้ง")
    if not callable(can_save):
        raise ValueError("กรุณาเลือกพนักงานจากห้องที่เชื่อมต่ออยู่")
    key = (root, str(target["identity"]), str(target.get("room", "")), str(target["name"]))
    old = _windows.get(key)
    if old is not None and old.winfo_exists():
        old.deiconify()
        old.lift()
        return old
    if store is None:
        store = get_shared_store(root)
    window = DepartmentManager(root, store, admin_name, target, can_save, source_api, room_people)
    _windows[key] = window
    def forget(event):
        if event.widget is window and _windows.get(key) is window:
            _windows.pop(key, None)
    window.bind("<Destroy>", forget, add="+")
    return window


class DepartmentManager(tk.Toplevel):
    """All form changes and saves belong to exactly one selected person."""
    def __init__(self, root, store, admin_name="", person=None, can_save=None, source_api=None, room_people=dict):
        super().__init__(root)
        self.store = store
        self._target = copy.deepcopy(person)
        self._can_save = can_save
        self._source_api = source_api
        self._room_people = room_people  # The room's current {name: status}; bound people carry their user_id.
        self._runtime_loaded = False
        self._runtime_binding = None
        self._revision = None
        self._inspection = None
        self._resolved_person = None
        self._choice_inspection = None
        self._picker = None
        self._picker_note = ""
        self._busy = False
        self._phase = None
        self._generation = 0
        self._confirmed_purposes = set()
        self._explicit_edit = False
        self._auto_timer = None
        self._auto_waiting = False
        self._results = queue.Queue()
        self._closed = threading.Event()
        self._edit_buttons = []
        self.active_status = tk.StringVar(value="กำลังโหลดแหล่งข้อมูลที่ใช้งานจริง…")
        self.match_status = tk.StringVar()
        self.title("ตั้งค่ากลุ่มรายบุคคล" + ("" if source_api else " · แบบร่าง"))
        self.configure(bg=C["bg"])
        self.geometry(f"{min(940, self.winfo_screenwidth()-50)}x{min(760, self.winfo_screenheight()-85)}+30+35")
        self.minsize(860, 600)
        self.selected_name = None
        self._drafts = {}
        self._dirty = set()
        self._catalog_listeners = []
        self.groups = {purpose: None for purpose in ALL_PURPOSES}
        self.department = tk.StringVar()
        self.feedback = tk.StringVar(value="เลือกพนักงาน แล้วกำหนดกลุ่มของคนนั้น")
        self._styles()
        self._header(admin_name)
        footer = tk.Frame(self, bg=C["panel"], padx=20, pady=10)
        footer.pack(side="bottom", fill="x")
        self._label(footer, textvariable=self.feedback, font=SMALL, fg=C["muted"],
                    wraplength=760, justify="left").pack(side="left", fill="x", expand=True)
        self._button(footer, "ปิด", self.destroy).pack(side="right", padx=(12, 0))
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=18, pady=16)
        self._person_pane(body)
        self._select_person(self._target["name"])
        self.after(100, self.lift)
        self.bind("<Destroy>", self._on_destroy, add="+")
        if self._source_api:
            self.after(50, self._load_active)
            self.after(100, self._poll_results)

    def _styles(self):
        style = ttk.Style(self)
        style.configure("PersonPreview.Treeview", background=C["field"], fieldbackground=C["field"],
                        foreground=C["text"], rowheight=38, font=SMALL, borderwidth=0)
        style.configure("PersonPreview.Treeview.Heading", background=C["panel"], foreground=C["gold_light"],
                        font=("Leelawadee UI", 10, "bold"), relief="flat")
        style.map("PersonPreview.Treeview", background=[("selected", C["blue"])], foreground=[("selected", "white")])
        style.configure("PersonPreview.TCombobox", fieldbackground=C["field"], background=C["panel"],
                        foreground=C["text"], arrowcolor=C["gold_light"], padding=5)
        style.map("PersonPreview.TCombobox", fieldbackground=[("readonly", C["field"])],
                  foreground=[("readonly", C["text"])], selectbackground=[("readonly", C["field"])],
                  selectforeground=[("readonly", C["text"])])

    def _label(self, parent, text=None, **kwargs):
        values = dict(bg=parent.cget("bg"), fg=C["text"], font=FONT, anchor="w")
        values.update(kwargs)
        if text is not None:
            values["text"] = text
        return tk.Label(parent, **values)

    def _button(self, parent, text, command, primary=False, **kwargs):
        values = dict(text=text, command=command, font=("Leelawadee UI", 10, "bold"),
                      bg=C["gold"] if primary else C["card"], fg=C["bg"] if primary else C["text"],
                      activebackground=C["gold_light"] if primary else C["blue"],
                      activeforeground=C["bg"] if primary else "white", relief="flat", bd=0,
                      padx=14, pady=8, cursor="hand2")
        values.update(kwargs)
        return tk.Button(parent, **values)

    def _entry(self, parent, variable):
        return tk.Entry(parent, textvariable=variable, font=FONT, bg=C["field"], fg=C["text"],
                        insertbackground=C["gold_light"], relief="flat", highlightthickness=1,
                        highlightbackground=C["muted"], highlightcolor=C["gold"])

    def _header(self, admin_name):
        header = tk.Frame(self, bg=C["panel"], padx=22, pady=14)
        header.pack(fill="x")
        self._button(header, "จัดการบัญชีและกลุ่ม", self._open_registry).pack(side="right", padx=(12, 0))
        self._label(header, "ตั้งค่ากลุ่มรายบุคคล", font=("Leelawadee UI", 21, "bold"),
                    fg=C["gold_light"]).pack(anchor="w")
        subtitle = f"ตั้งค่าสำหรับ {self._target['name']} เท่านั้น  •  ห้อง {self._target.get('room', '')}"
        self._label(header, subtitle,
                    font=SMALL, fg=C["muted"]).pack(anchor="w", pady=(4, 0))
        banner = tk.Frame(self, bg="#26321F", padx=22, pady=7)
        banner.pack(fill="x")
        notice = ("เลือกกลุ่มให้ครบ โปรแกรมจะเชื่อมเฉพาะคนนี้อัตโนมัติ • พนักงานคนอื่นใช้แหล่งเดิม"
                  if self._source_api else "การตั้งค่าเตรียมไว้ ยังไม่เปลี่ยนแหล่งข้อมูลจริง • ONLINE ยังใช้ตัวอ่านเดิม")
        self._label(banner, notice,
                    font=SMALL, fg="#D7EAB8").pack(anchor="w")

    def _person_pane(self, body):
        right = tk.Frame(body, bg=C["bg"])
        right.pack(side="left", fill="both", expand=True)
        save_row = tk.Frame(right, bg=C["bg"], pady=10)
        save_row.pack(side="bottom", fill="x")
        if self._source_api:
            self.retry_button = self._button(save_row, "ลองเชื่อมใหม่", self._retry_auto, primary=True)
            self.retry_button.pack(side="right")
            self.choose_button = self._button(save_row, "เลือกบัญชีเอง", self._choose_account)  # Shown when offered.
            self.original_button = self._button(save_row, "กลับไปใช้แหล่งเดิม", self._return_original)
            self.original_button.pack(side="left")
            self.retry_button.configure(state="disabled")
            self.original_button.configure(state="disabled")
        else:
            self.save_button = self._button(save_row, "บันทึกเฉพาะคนนี้ (แบบร่าง)", self._save_person, primary=True)
            self.save_button.pack(side="right")
            self._label(save_row, "ไม่เปลี่ยนคนอื่น", fg=C["muted"], font=SMALL).pack(side="left")
        canvas = tk.Canvas(right, bg=C["bg"], bd=0, highlightthickness=0)
        scrollbar = ttk.Scrollbar(right, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        form = tk.Frame(canvas, bg=C["bg"], padx=2)
        item = canvas.create_window((0, 0), window=form, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(item, width=e.width))
        form.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        self.form_canvas = canvas
        title_row = tk.Frame(form, bg=C["bg"])
        title_row.pack(fill="x", pady=(0, 12))
        self.person_title = self._label(title_row, "", font=("Leelawadee UI", 21, "bold"), fg=C["gold_light"])
        self.person_title.pack(side="left")
        self._label(title_row, "ตั้งค่าเฉพาะคนนี้", font=SMALL, fg=C["muted"]).pack(side="right", padx=10)
        department_row = tk.Frame(form, bg=C["panel"], padx=14, pady=12)
        if not self._source_api:
            department_row.pack(fill="x", pady=(0, 12))
        self._label(department_row, "แผนกของคนนี้", font=SMALL).pack(side="left", padx=(0, 16))
        self.department_combo = ttk.Combobox(department_row, textvariable=self.department,
                                             values=self.store.departments(), state="readonly", font=FONT, width=23,
                                             style="PersonPreview.TCombobox")
        self.department_combo.pack(side="right", fill="x", expand=True)
        self.department_combo.bind("<<ComboboxSelected>>", self._department_changed)
        if self._source_api:
            status_row = tk.Frame(form, bg=C["panel"], padx=14, pady=10)
            status_row.pack(fill="x", pady=(0, 12))
            self.reload_button = self._button(status_row, "โหลดการตั้งค่าปัจจุบัน", self._load_active)
            self.reload_button.pack(side="right")
            self._label(status_row, textvariable=self.active_status, font=SMALL, fg=C["gold_light"],
                        wraplength=460, justify="left").pack(side="left", fill="x", expand=True)
        self._label(form, "กลุ่มที่ใช้สำหรับพนักงานคนนี้", font=("Leelawadee UI", 12, "bold")).pack(anchor="w", pady=(0, 9))
        self.group_labels = {}
        for purpose, title in PURPOSES.items():
            card = tk.Frame(form, bg=C["panel"], padx=14, pady=10)
            card.pack(fill="x", pady=(0, 8))
            actions = tk.Frame(card, bg=C["panel"])
            actions.pack(side="right", padx=(10, 0))
            choose = self._button(actions, "เลือกกลุ่ม", lambda p=purpose: self._choose_group(p))
            choose.pack()
            clear_text = {"attendance": "ไม่ใช้เช็คชื่อ", "activity": "ไม่ใช้กิจกรรม"}[purpose] if self._source_api else "ล้าง"
            clear = self._button(actions, clear_text, lambda p=purpose: self._clear_group(p), font=SMALL, pady=2)
            clear.pack(pady=(3, 0))
            self._edit_buttons.extend((choose, clear))
            text = tk.Frame(card, bg=C["panel"])
            text.pack(side="left", fill="both", expand=True)
            self._label(text, title, font=("Leelawadee UI", 11, "bold"), fg=C["gold_light"]).pack(anchor="w")
            label = self._label(text, "ยังไม่เลือกกลุ่ม", fg=C["muted"], font=SMALL, wraplength=390, justify="left")
            label.pack(anchor="w", pady=(4, 0))
            text.bind("<Configure>", lambda e, target=label: target.configure(wraplength=max(130, e.width-4)))
            self.group_labels[purpose] = label
        if self._source_api:
            self.match_label = self._label(form, textvariable=self.match_status, font=FONT, fg=C["gold_light"],
                                          wraplength=710, justify="left")
            self.match_label.pack(anchor="w", pady=(8, 4))
        note = ("เลือกกลุ่มเช็คชื่อและกลุ่มกิจกรรม โปรแกรมจะค้นชื่อและเชื่อมให้ทันที\nหากใช้กิจกรรมอย่างเดียว ให้กด ‘ไม่ใช้เช็คชื่อ’ แล้วเลือกกลุ่มกิจกรรม"
                if self._source_api else "บันทึกกลุ่มเตรียมไว้สำหรับพนักงานคนนี้เท่านั้น\nสถานะ ผลเช็คชื่อ เวลา และการเตือนจริงยังใช้แหล่งข้อมูลเดิม")
        self._label(form, note,
                    fg=C["muted"], font=SMALL, wraplength=570, justify="left").pack(anchor="w", pady=(7, 3))
        self._bind_scroll(form, canvas)

    def _bind_scroll(self, widget, canvas):
        if not isinstance(widget, (ttk.Combobox, ttk.Treeview, ttk.Scrollbar)):
            widget.bind("<MouseWheel>", lambda e: self._scroll(canvas, e), add="+")
        for child in widget.winfo_children():
            self._bind_scroll(child, canvas)

    @staticmethod
    def _scroll(canvas, event):
        if event.delta and canvas.yview() != (0.0, 1.0):
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

    def _capture_form(self):
        if self.selected_name:
            self._drafts[self.selected_name] = {"name": self.selected_name, "department": self.department.get(),
                                                "policy": self._current_policy, "groups": copy.deepcopy(self.groups)}

    def _select_person(self, name):
        if self._target and name != self._target["name"]:
            raise ValueError("หน้าต่างนี้ใช้ตั้งค่าเฉพาะพนักงานที่คลิกขวาเลือกมา")
        self._capture_form()
        self.selected_name = name
        saved = copy.deepcopy(self._drafts.get(name) or self.store.get_person(name) or {})
        self.department.set(saved.get("department", ""))
        self._current_policy = saved.get("policy", "manual")
        saved_groups = saved.get("groups") or {}
        self.groups = {purpose: copy.deepcopy(saved_groups.get(purpose)) for purpose in ALL_PURPOSES}
        self.person_title.configure(text=name)
        self._refresh_groups()
        self.feedback.set(f"กำลังตั้งค่าเฉพาะ {name}" + (" · มีแบบร่างที่ยังไม่บันทึก" if name in self._dirty else ""))
        self.form_canvas.yview_moveto(0)

    def _department_changed(self, _event=None):
        previous = self._drafts.get(self.selected_name) or self.store.get_person(self.selected_name) or {}
        if previous.get("department", "") == self.department.get():
            return
        self.groups = {purpose: None for purpose in ALL_PURPOSES}
        self._changed()
        self._refresh_groups()
        self.feedback.set(f"เปลี่ยนแผนกของ {self.selected_name} ในแบบร่าง · เลือกกลุ่มใหม่สำหรับคนนี้")

    def _changed(self):
        self._generation += 1
        self._clear_inspection()
        self._dirty.add(self.selected_name)
        self._capture_form()

    def _refresh_groups(self):
        for purpose, label in self.group_labels.items():
            group = self.groups.get(purpose)
            empty = ({"attendance": "ไม่ใช้เช็คชื่อ", "activity": "ไม่ใช้กิจกรรม"}[purpose]
                     if self._source_api and purpose in self._confirmed_purposes else "ยังไม่เลือกกลุ่ม")
            label.configure(text=f"{group['title']}\nID {group['id']}" if group else empty,
                            fg=C["text"] if group else C["muted"])

    def _clear_group(self, purpose):
        self._set_group(purpose, None)

    def _set_group(self, purpose, group):
        if self._busy and self._phase != "inspect":
            return False
        if self._source_api and (not self._runtime_loaded or not self._target_current()):
            return False
        self.groups[purpose] = copy.deepcopy(group)
        if self._source_api:
            self._confirmed_purposes.add(purpose)
            self._explicit_edit = True
        self._changed()
        self._refresh_groups()
        if self._source_api:
            self._schedule_auto()
        else:
            self.feedback.set(f"ปรับกลุ่ม{PURPOSES[purpose]}ของ {self.selected_name} ในแบบร่าง")
        return True

    def _save_person(self):
        if self._source_api:
            return self._retry_auto()
        if self._target:
            try:
                valid_target = callable(self._can_save) and bool(self._can_save())
            except Exception:
                valid_target = False
            if not valid_target:
                self.feedback.set("รายชื่อหรือการเชื่อมต่อเปลี่ยนแล้ว กรุณาปิดหน้าต่างนี้และคลิกขวาเลือกพนักงานอีกครั้ง")
                return
        if not self.selected_name or self.department.get() not in self.store.departments():
            self.feedback.set("เลือกแผนกของพนักงานคนนี้ก่อนบันทึก")
            return
        try:
            self.store.assign_registered_person(self.selected_name, self.department.get(), copy.deepcopy(self.groups), self._current_policy)
        except ValueError as error:
            messagebox.showerror("ตรวจสอบแบบร่าง", str(error), parent=self)
            return
        except Exception:
            messagebox.showerror("บันทึกไม่สำเร็จ", "ไม่สามารถบันทึกแบบร่างในเครื่องนี้ได้", parent=self)
            return
        self._capture_form()
        self._dirty.discard(self.selected_name)
        self.feedback.set(f"บันทึกเฉพาะ {self.selected_name} แล้ว (แบบร่าง) · พนักงานคนอื่นไม่เปลี่ยน")

    def _on_destroy(self, event):
        if event.widget is self:
            self._closed.set()
            if self._auto_timer is not None:
                self.after_cancel(self._auto_timer)
                self._auto_timer = None

    def _target_current(self):
        try:
            return not self._closed.is_set() and callable(self._can_save) and bool(self._can_save())
        except Exception:
            return False

    def _clear_inspection(self):
        self._inspection = None
        self._resolved_person = None
        self._choice_inspection = None
        self._picker_note = ""
        if self._source_api:
            self._close_picker()
            self.match_status.set("")
            self._refresh_controls()

    def _refresh_controls(self):
        if not self._source_api:
            return
        ready = self._runtime_loaded and not self._busy
        self.reload_button.configure(state="disabled" if self._busy else "normal")
        self.original_button.configure(state="normal" if ready and self._runtime_binding else "disabled")
        self.retry_button.configure(state="normal" if ready and self._choices_ready() else "disabled")
        editable = self._runtime_loaded and (not self._busy or self._phase == "inspect")
        for button in self._edit_buttons:
            button.configure(state="normal" if editable else "disabled")
        offered = self._choices_ready() and bool(self._offered())
        self._show_choice(offered)
        self.choose_button.configure(state="normal" if offered and not self._busy else "disabled")
        self._render_picker()

    def _start_operation(self, operation, success, message, may_change=False, phase="read"):
        if self._busy:
            return
        if not self._target_current():
            self._tell(str(PersonSourceError("stale_target")))
            return
        self._busy = True
        self._phase = phase
        generation = self._generation
        self.feedback.set(message)
        self._refresh_controls()
        # The worker never touches Tk. Only validated metadata enters the queue.
        def work():
            try:
                result, error = operation(), None
            except PersonSourceError as exc:
                result, error = None, exc
            except Exception:
                result, error = None, PersonSourceError("unavailable")
            if not self._closed.is_set():
                self._results.put((generation, success, result, error, may_change, phase))
        threading.Thread(target=work, daemon=True, name="person-source-request").start()

    def _poll_results(self):
        if self._closed.is_set():
            return
        try:
            while True:
                generation, success, result, error, may_change, phase = self._results.get_nowait()
                self._busy = False
                self._phase = None
                if not self._target_current():
                    error = PersonSourceError("stale_target")
                elif generation != self._generation:
                    if phase == "inspect":
                        self._schedule_auto()
                        self._refresh_controls()
                        continue
                    error = PersonSourceError("unverified")
                if error and error.code == "account_conflict":
                    listed = self._room_people().get(self.selected_name) or {}
                    if listed.get("source_revision", self._revision) != self._revision:
                        error = PersonSourceError("revision_conflict")  # Another admin changed this same person.
                if error and self._keeps_list(error.code, phase):
                    self._tell(str(PersonSourceError("search_failed") if phase == "search"
                                   and error.code in {"unavailable", "invalid_response"} else error))
                elif error:
                    self._clear_inspection()
                    safe_before_apply = {"person_not_found", "person_ambiguous", "unverified", "login_required",
                                         "group_unavailable", "evidence_missing", "session_invalid", "invalid_token",
                                         "rate_limited", "service_busy", "client_update_required",
                                         "invalid_state", "account_changed"}
                    if (may_change and error.code not in safe_before_apply) or error.code in {"stale_target", "revision_conflict"}:
                        self._runtime_loaded = False
                        self.active_status.set("ยังไม่ยืนยันการตั้งค่าปัจจุบัน · กรุณาโหลดใหม่")
                    self.feedback.set(str(error))
                    self.match_status.set(str(error))
                    self.match_label.configure(fg=C["red"])
                else:
                    success(result)
                self._refresh_controls()
        except queue.Empty:
            pass
        self.after(100, self._poll_results)

    def _load_active(self):
        if self._busy:
            return
        self._runtime_loaded = False
        self._clear_inspection()
        target = copy.deepcopy(self._target)
        self._start_operation(lambda: self._source_api.get(target, self._target_current),
                              self._accept_active, "กำลังโหลดแหล่งข้อมูลที่ใช้งานจริง…", may_change=True, phase="load")

    def _accept_active(self, response):
        # This is called only after PersonSourceAPI validates the server ACK.
        self._runtime_binding = copy.deepcopy(response["binding"])
        self._revision = response["revision"]
        self._runtime_loaded = True
        self._generation += 1
        self._clear_inspection()
        self._confirmed_purposes = set(PURPOSES) if self._runtime_binding else set()
        self._explicit_edit = False
        self._auto_waiting = False
        if self._runtime_binding:
            binding = self._runtime_binding
            self.groups = {purpose: copy.deepcopy(binding["groups"].get(purpose)) for purpose in ALL_PURPOSES}
            self.active_status.set(f"ใช้งานกลุ่มเฉพาะคนนี้แล้ว\n{binding['source_username']}")
        else:
            self.active_status.set("ใช้งานแหล่งข้อมูลเดิมของโปรแกรม")
        self._refresh_groups()
        self._dirty.discard(self.selected_name)
        self.feedback.set(f"โหลดการตั้งค่าจริงของ {self.selected_name} แล้ว · เลือกกลุ่มเพื่อเชื่อมเฉพาะคนนี้อัตโนมัติ")

    def _choices_ready(self):
        return (self._runtime_loaded and self._explicit_edit
                and set(PURPOSES) <= self._confirmed_purposes
                and any(self.groups.get(purpose) for purpose in PURPOSES))

    def _schedule_auto(self):
        if not self._source_api:
            return
        if self._auto_timer is not None:
            self.after_cancel(self._auto_timer)
            self._auto_timer = None
        self._auto_waiting = False
        if not self._choices_ready():
            missing = [title for purpose, title in PURPOSES.items() if purpose not in self._confirmed_purposes]
            notice = ("เลือกกลุ่มหรือระบุไม่ใช้: " + " / ".join(missing)) if missing else "เลือกอย่างน้อยหนึ่งกลุ่มเพื่อเชื่อมพนักงานคนนี้"
            self.match_status.set(notice)
            self.match_label.configure(fg=C["gold_light"])
            self.feedback.set(notice)
            self._refresh_controls()
            return
        self.match_status.set("กำลังเตรียมเชื่อมกลุ่มให้พนักงานคนนี้…")
        self.match_label.configure(fg=C["gold_light"])
        self._auto_timer = self.after(400, self._auto_start)
        self._refresh_controls()

    def _auto_start(self):
        self._auto_timer = None
        if not self._choices_ready() or self._closed.is_set():
            return
        if self._busy:
            self._auto_waiting = True
            return
        self._verify_groups()

    def _retry_auto(self):
        if self._busy or not self._choices_ready():
            return
        if self._auto_timer is not None:
            self.after_cancel(self._auto_timer)
            self._auto_timer = None
        self._verify_groups()

    def _verify_groups(self):
        if self._busy or not self._choices_ready():
            return
        target, groups = copy.deepcopy(self._target), copy.deepcopy(self.groups)
        generation = self._generation
        current = lambda: self._target_current() and self._generation == generation
        self._clear_inspection()
        self.match_status.set("กำลังตรวจกลุ่มและค้นหาชื่อพนักงาน…")
        self.match_label.configure(fg=C["gold_light"])
        self._start_operation(lambda: self._source_api.inspect(target, groups, current),
                              self._accept_inspection, "กำลังตรวจสิทธิ์เข้ากลุ่มและค้นหลักฐานของพนักงาน…", phase="inspect")

    def _accept_inspection(self, response):
        bound, by_hand = self._runtime_binding, ""
        try:
            candidate = resolved_person(self._target["name"], response)
            message = self._taken(candidate)
            if message:
                message += " ถ้าคนนี้ใช้บัญชีอื่น ให้กด ‘เลือกบัญชีเอง’"
            elif bound and bound["telegram_user_id"] != candidate["user_id"]:
                message = ("คนนี้ผูกกับอีกบัญชีอยู่แล้ว และพบบัญชีอื่นที่ชื่อตรงกันในกลุ่มที่เลือก จึงยังไม่เปลี่ยนให้ "
                           "กด ‘เลือกบัญชีเอง’ เพื่อยืนยันบัญชีที่จะใช้")
        except PersonSourceError as error:
            message, by_hand = str(error), " หรือกด ‘เลือกบัญชีเอง’ เพื่อเลือกจากบัญชีที่อยู่ในกลุ่ม"
        if message:  # Nothing is bound without the admin, who may still pick an account by hand.
            self._clear_inspection()
            self._choice_inspection = copy.deepcopy(response)
            if self._offered():
                message += by_hand
            self.match_status.set(message)
            self.match_label.configure(fg=C["red"])
            self.feedback.set(message)
            self._refresh_controls()
            return
        self._inspection = copy.deepcopy(response)
        self._resolved_person = candidate
        self.match_status.set(f"พบ {candidate['username']} ในกลุ่มแล้ว")
        self.match_label.configure(fg=C["gold_light"])
        self.feedback.set(f"พบชื่อของ {self.selected_name} แล้ว · กำลังเปิดใช้งานเฉพาะคนนี้")
        self._refresh_controls()
        self._activate_person()

    def _activate_person(self):
        if self._busy or not self._choices_ready():
            return
        candidate = self._resolved_person
        if not self._inspection or not candidate:
            self.feedback.set(str(PersonSourceError("unverified")))
            return
        target, groups = copy.deepcopy(self._target), copy.deepcopy(self.groups)
        inspection, user_id = copy.deepcopy(self._inspection), candidate["user_id"]
        revision = self._revision
        generation = self._generation
        current = lambda: self._target_current() and self._generation == generation
        def accepted(response):
            self._accept_active(response)
            self.feedback.set(f"เปิดใช้งานกลุ่มที่เลือกให้ {self.selected_name} แล้ว · พนักงานคนอื่นไม่เปลี่ยน")
            self.match_status.set(f"เชื่อมกลุ่มให้ {self.selected_name} สำเร็จแล้ว")
            self.match_label.configure(fg=C["green"])
        self._start_operation(lambda: self._source_api.apply(target, groups, inspection, user_id,
                                                           revision, current), accepted,
                              "กำลังเปิดใช้งานเฉพาะพนักงานคนนี้…", may_change=True, phase="apply")

    def _offered(self):
        """Accounts seen in the selected groups, kept only while the admin has to choose one."""
        return (self._choice_inspection or {}).get("candidates") or []

    def _taken(self, account):
        """Why the account cannot be used: someone else in this room has it.

        The server refuses that only for accounts bound through the same Telegram login.
        """
        bound, user_id = self._runtime_binding, account["user_id"]
        if not self._target_current():
            return ""  # The next request says so; the holder may be this person, back with the name typed another way.
        if bound and bound["telegram_user_id"] == user_id:
            return ""
        for name, info in self._room_people().items():
            if name != self.selected_name and info.get("user_id") == user_id:
                return (f"บัญชี {account['username']} ใช้กับ {name} อยู่แล้ว ถ้าจะให้คนนี้ใช้แทน ให้คลิกขวาที่ {name} "
                        "เลือก ‘จับคู่กลุ่ม Telegram’ แล้วกด ‘กลับไปใช้แหล่งเดิม’ ก่อน จากนั้นกลับมาเชื่อมอีกครั้ง")
        return ""

    def _keeps_list(self, code, phase):
        """After an answer that changed nothing, the accounts already listed stay usable for another try."""
        if phase == "search":
            return code not in {"stale_target", "unverified", "login_required", "session_invalid", "invalid_token"}
        return bool(self._offered()) and code in {"rate_limited", "invalid_state", "service_busy", "account_conflict"}

    def _tell(self, text):
        """The picker covers this window's footer, so it shows the same message."""
        self._picker_note = text
        self.feedback.set(text)
        self._render_picker()

    def _show_choice(self, offered):
        if offered:
            self.choose_button.pack(side="right", padx=(0, 10))
        else:
            self.choose_button.pack_forget()

    def _choose_account(self):
        if self._busy or not self._offered():
            return
        if self._picker is None or not self._picker.winfo_exists():
            self._picker_note = ""
            self._picker = AccountPicker(self, self.selected_name, self._use_account, self._search_accounts)
        self._render_picker()
        self._picker.lift()

    def _render_picker(self):
        if self._picker is not None and self._picker.winfo_exists():
            self._picker.show(account_rows(self._choice_inspection), limited=len(self._offered()) >= MAX_ACCOUNTS,
                              busy=self._busy, note=self.feedback.get() if self._busy else self._picker_note)

    def _close_picker(self):
        picker, self._picker = self._picker, None
        if picker is not None and picker.winfo_exists():
            picker.destroy()

    def _search_accounts(self, text):
        """Ask the reader again when its capped list may have left the wanted account out."""
        if self._busy or not self._offered() or not self._choices_ready():
            return
        target, groups = copy.deepcopy(self._target), copy.deepcopy(self.groups)
        generation = self._generation
        current = lambda: self._target_current() and self._generation == generation
        def accepted(response):
            self._choice_inspection = copy.deepcopy(response)
            found = any(name_hit(text, person["username"]) for person in response["candidates"])
            self._picker_note = "" if found else (
                "ค้นในกลุ่มแล้ว ไม่พบชื่อนี้ · ลองพิมพ์แค่ชื่อ ไม่ต้องใส่แผนก หรือให้พนักงานส่งรูปหรือกดบอทก่อน")
            self.feedback.set(self._picker_note or "ค้นบัญชีในกลุ่มแล้ว · เลือกบัญชีของพนักงานคนนี้")
        self._start_operation(lambda: self._source_api.inspect(target, groups, current, search=text), accepted,
                              "กำลังค้นบัญชีในกลุ่มที่เลือก…", phase="search")

    def _use_account(self, account, parent=None):
        """Bind the account the admin picked; a hand-picked identity always needs a confirmation."""
        inspection = self._choice_inspection
        if self._busy or not self._offered() or not self._choices_ready():
            return
        username, taken = account["username"], self._taken(account)
        if taken:
            self._tell(taken)
            return
        if not messagebox.askyesno("ยืนยันบัญชี Telegram",
                                   f"ใช้บัญชี Telegram นี้กับ {self.selected_name} หรือไม่?\n\n{username}\n"
                                   f"ส่งรูปล่าสุด {account['photo'] or '–'} · กดบอทล่าสุด {account['activity'] or '–'}\n\n"
                                   f"การเช็คชื่อและการเตือนของ {self.selected_name} จะอ่านจากบัญชีนี้ กรุณาตรวจให้ตรงคน",
                                   parent=parent or self):
            return
        if self._busy or self._choice_inspection is not inspection or not self._choices_ready():
            self.feedback.set(str(PersonSourceError("unverified")))  # The list changed while the question was open.
            return
        taken = self._taken(account)  # Another admin can have given it away while the question was open.
        if taken:
            self._tell(taken)
            return
        target, groups, revision = copy.deepcopy(self._target), copy.deepcopy(self.groups), self._revision
        generation = self._generation
        current = lambda: self._target_current() and self._generation == generation
        def accepted(response):
            self._accept_active(response)
            self.feedback.set(f"เปิดใช้งานบัญชี {username} ให้ {self.selected_name} แล้ว · พนักงานคนอื่นไม่เปลี่ยน")
            self.match_status.set(f"เชื่อม {self.selected_name} กับบัญชี {username} สำเร็จแล้ว")
            self.match_label.configure(fg=C["green"])
        self._start_operation(lambda: self._source_api.apply_account(target, groups, inspection, account,
                                                                   revision, current), accepted,
                              "กำลังเชื่อมบัญชีที่เลือกให้พนักงานคนนี้…", may_change=True, phase="apply")

    def _return_original(self):
        if self._busy or not self._runtime_loaded or not self._runtime_binding:
            return
        if not messagebox.askyesno("กลับไปใช้แหล่งเดิม",
                                   f"ให้ {self.selected_name} กลับไปใช้แหล่งข้อมูลเดิมของโปรแกรมหรือไม่?", parent=self):
            return
        target, revision = copy.deepcopy(self._target), self._revision
        def accepted(response):
            self._accept_active(response)
            self.feedback.set(f"{self.selected_name} กลับไปใช้แหล่งข้อมูลเดิมแล้ว")
        self._start_operation(lambda: self._source_api.clear(target, revision, self._target_current), accepted,
                              "กำลังเปลี่ยนกลับไปใช้แหล่งข้อมูลเดิม…", may_change=True, phase="apply")

    def _open_registry(self):
        try:
            from admin_group_registry import open_registry
            return open_registry(self._root(), store=self.store)
        except Exception:
            messagebox.showerror("เปิดหน้าจอไม่สำเร็จ", "ไม่สามารถเปิดหน้าจัดการบัญชีและกลุ่มได้ กรุณาลองใหม่", parent=self)

    def _catalog_caption(self):
        if getattr(self.store, "catalog_is_live", False):
            return getattr(self.store, "catalog_updated_at", "รายการที่อ่านจาก Telegram ในครั้งนี้")
        if getattr(self.store, "catalog_is_demo", True):
            return "ยังไม่ได้โหลดกลุ่มจาก Telegram"
        return getattr(self.store, "catalog_updated_at", "รายการที่บันทึกไว้") + " · ยังไม่ได้ค้น Telegram สด"

    def _on_telegram_catalog(self, payload):
        if not self.winfo_exists() or not isinstance(payload, dict):
            return
        groups, accounts = payload.get("groups"), payload.get("accounts")
        if not isinstance(groups, list) or not isinstance(accounts, list):
            self.feedback.set("รายการกลุ่มที่ได้รับไม่ครบ กรุณาโหลดจาก Telegram ใหม่")
            return
        clean_accounts = [{"id": str(a["id"]), "label": str(a["label"]), "status": "connected"}
                          for a in accounts if isinstance(a, dict) and a.get("id") and a.get("label")]
        known_accounts = {a["id"] for a in clean_accounts}
        clean_groups = [{key: str(g.get(key, "")) for key in ("id", "title", "account_id", "account_label")}
                        for g in groups if isinstance(g, dict) and g.get("id") and g.get("title")
                        and str(g.get("account_id", "")) in known_accounts]
        if not clean_accounts:
            self.feedback.set("ยังไม่พบบัญชี Telegram ที่เชื่อมต่อสำเร็จ")
            return
        self.store.catalog = clean_groups
        self.store.accounts = clean_accounts
        self.store.catalog_is_demo = False
        self.store.catalog_is_live = True
        try:
            stamp = datetime.fromisoformat(str(payload.get("captured_at", "")).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
        except ValueError:
            stamp = datetime.now(timezone.utc)
        local_time = stamp.astimezone(timezone(timedelta(hours=7))).strftime("%H:%M:%S")
        self.store.catalog_updated_at = f"อ่านจาก Telegram ในครั้งนี้ · อัปเดต {local_time} น."
        self.feedback.set(f"อ่านกลุ่มจาก Telegram แล้ว {len(clean_groups)} กลุ่ม · เลือกกลุ่มให้ {self.selected_name} ได้")
        for manager in tuple(_windows.values()):
            if manager.winfo_exists() and manager.store is self.store:
                for callback in tuple(manager._catalog_listeners):
                    callback()

    def _choose_group(self, purpose):
        if (self._busy and self._phase != "inspect") or (self._source_api and not self._runtime_loaded):
            return
        if not self._source_api and self.department.get() not in self.store.departments():
            self.feedback.set("เลือกแผนกของพนักงานคนนี้ก่อนเลือกกลุ่ม")
            return
        name = self.selected_name
        department = self.department.get()
        dialog = tk.Toplevel(self)
        dialog.title(f"เลือกกลุ่ม{PURPOSES[purpose]} · {name}")
        dialog.configure(bg=C["bg"])
        dialog.geometry(f"790x530+{self.winfo_x()+100}+{self.winfo_y()+90}")
        dialog.minsize(640, 440)
        dialog.transient(self)
        pane = tk.Frame(dialog, bg=C["bg"], padx=20, pady=16)
        pane.pack(fill="both", expand=True)
        self._label(pane, f"{name}  /  {PURPOSES[purpose]}", font=("Leelawadee UI", 16, "bold"), fg=C["gold_light"]).pack(anchor="w")
        scope = "ทุกหมวดที่แอดมินเพิ่มไว้" if self._source_api else department
        source_label = self._label(pane, f"{scope} · {PURPOSES[purpose]}", fg=C["muted"], font=SMALL,
                                   wraplength=720, justify="left")
        source_label.pack(anchor="w", pady=(5, 8))
        self._button(pane, "จัดการบัญชีและกลุ่ม", self._open_registry).pack(anchor="e", pady=(0, 10))
        actions = tk.Frame(pane, bg=C["bg"])
        actions.pack(side="bottom", fill="x", pady=(12, 0))
        self._label(actions, "ใช้กับคนที่เลือกเท่านั้น", fg=C["muted"], font=SMALL).pack(side="left")
        search = tk.Frame(pane, bg=C["bg"])
        search.pack(fill="x", pady=(0, 10))
        query = tk.StringVar()
        account = tk.StringVar(value="ทุกบัญชี")
        self._label(search, "ชื่อ / ID", font=SMALL).pack(side="left", padx=(0, 8))
        self._entry(search, query).pack(side="left", fill="x", expand=True, ipady=6)
        accounts_combo = ttk.Combobox(search, textvariable=account, values=["ทุกบัญชี"], state="readonly", width=16,
                                       font=SMALL, style="PersonPreview.TCombobox")
        accounts_combo.pack(side="right", padx=(8, 0))
        columns = (("title", "ชื่อกลุ่ม", 250), ("id", "รหัสกลุ่ม", 155),
                   ("department", "หมวด", 130), ("account", "บัญชีที่เคยเพิ่ม", 130)) if self._source_api else (
                       ("title", "ชื่อกลุ่ม", 350), ("id", "รหัสกลุ่ม", 155), ("account", "บัญชี", 120))
        tree = ttk.Treeview(pane, columns=tuple(item[0] for item in columns), show="headings", selectmode="browse", style="PersonPreview.Treeview")
        for column, title, width in columns:
            tree.heading(column, text=title, anchor="w")
            tree.column(column, width=width, minwidth=70)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        rows = {}
        def render(*_args):
            if not dialog.winfo_exists():
                return
            catalog = self.store.registered_groups(department=None if self._source_api else department, purpose=purpose)
            account_labels = ["ทุกบัญชี"] + list(dict.fromkeys(str(g.get("account_label", "บัญชีในเครื่อง")) for g in catalog))
            accounts_combo.configure(values=account_labels)
            if account.get() not in account_labels:
                account.set("ทุกบัญชี")
            source_label.configure(text=f"{scope} · {PURPOSES[purpose]} · เพิ่มไว้แล้ว {len(catalog)} กลุ่ม"
                                   if catalog else "ยังไม่มีกลุ่มสำหรับส่วนนี้ · ให้แอดมินเพิ่มในหน้าจัดการบัญชีและกลุ่มก่อน")
            tree.delete(*tree.get_children())
            rows.clear()
            for index, group in enumerate(catalog):
                label = str(group.get("account_label", "บัญชีในเครื่อง"))
                if query.get().strip().casefold() not in f"{group.get('title', '')} {group.get('id', '')}".casefold():
                    continue
                if account.get() != "ทุกบัญชี" and account.get() != label:
                    continue
                iid = f"group-{index}"
                rows[iid] = group
                values = (group.get("title", ""), group.get("id", ""))
                if self._source_api:
                    values += (group.get("department", ""),)
                tree.insert("", "end", iid=iid, values=values + (label,))
        def choose():
            selection = tree.selection()
            if not selection:
                return
            if ((self._busy and self._phase != "inspect") or self.selected_name != name or self.department.get() != department
                    or not self._target_current()):
                messagebox.showinfo("เลือกพนักงานใหม่แล้ว", "กรุณาเปิดเลือกกลุ่มจากพนักงานที่ต้องการอีกครั้ง", parent=dialog)
                dialog.destroy()
                return
            group = rows[selection[0]]
            self._set_group(purpose, {key: str(group.get(key, "")) for key in ("id", "title", "account_id")})
            dialog.destroy()
        self._button(actions, f"ใช้กลุ่มนี้กับ {name}", choose, primary=True).pack(side="right")
        query.trace_add("write", render)
        account.trace_add("write", render)
        tree.bind("<Double-1>", lambda _e: choose())
        self._catalog_listeners.append(render)
        def closed(event):
            if event.widget is dialog and render in self._catalog_listeners:
                self._catalog_listeners.remove(render)
        dialog.bind("<Destroy>", closed, add="+")
        render()

    def _account_dialog(self):
        return self._open_registry()
