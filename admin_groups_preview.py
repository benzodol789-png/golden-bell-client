# -*- coding: utf-8 -*-
"""Prepared person-specific group settings; no automatic source activation."""
import copy
from datetime import datetime, timedelta, timezone
import tkinter as tk
from tkinter import ttk, messagebox

from admin_groups_store import DEPARTMENTS
from theme import C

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


def remember_telegram_catalog(root, payload):
    """A login from the lobby supplies the same group list to later person windows."""
    if not isinstance(payload, dict):
        return
    from admin_group_registry import accept_catalog
    accept_catalog(get_shared_store(root), payload)


def open_manager(root, admin_name="", store=None, person=None, can_save=None):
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
    window = DepartmentManager(root, store, admin_name, target, can_save)
    _windows[key] = window
    def forget(event):
        if event.widget is window and _windows.get(key) is window:
            _windows.pop(key, None)
    window.bind("<Destroy>", forget, add="+")
    return window


class DepartmentManager(tk.Toplevel):
    """All form changes and saves belong to exactly one selected person."""
    def __init__(self, root, store, admin_name="", person=None, can_save=None):
        super().__init__(root)
        self.store = store
        self._target = copy.deepcopy(person)
        self._can_save = can_save
        self.title("ตั้งค่ากลุ่มรายบุคคล · แบบร่าง")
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
        notice = "การตั้งค่าเตรียมไว้ ยังไม่เปลี่ยนแหล่งข้อมูลจริง • ONLINE ยังใช้ตัวอ่านเดิม"
        self._label(banner, notice,
                    font=SMALL, fg="#D7EAB8").pack(anchor="w")

    def _person_pane(self, body):
        right = tk.Frame(body, bg=C["bg"])
        right.pack(side="left", fill="both", expand=True)
        save_row = tk.Frame(right, bg=C["bg"], pady=10)
        save_row.pack(side="bottom", fill="x")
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
        department_row.pack(fill="x", pady=(0, 12))
        self._label(department_row, "แผนกของคนนี้", font=SMALL).pack(side="left", padx=(0, 16))
        self.department_combo = ttk.Combobox(department_row, textvariable=self.department,
                                             values=DEPARTMENTS, state="readonly", font=FONT, width=23,
                                             style="PersonPreview.TCombobox")
        self.department_combo.pack(side="right", fill="x", expand=True)
        self.department_combo.bind("<<ComboboxSelected>>", self._department_changed)
        self._label(form, "กลุ่มที่ใช้สำหรับพนักงานคนนี้", font=("Leelawadee UI", 12, "bold")).pack(anchor="w", pady=(0, 9))
        self.group_labels = {}
        for purpose, title in PURPOSES.items():
            card = tk.Frame(form, bg=C["panel"], padx=14, pady=10)
            card.pack(fill="x", pady=(0, 8))
            actions = tk.Frame(card, bg=C["panel"])
            actions.pack(side="right", padx=(10, 0))
            self._button(actions, "เลือกกลุ่ม", lambda p=purpose: self._choose_group(p)).pack()
            self._button(actions, "ล้าง", lambda p=purpose: self._clear_group(p), font=SMALL, pady=2).pack(pady=(3, 0))
            text = tk.Frame(card, bg=C["panel"])
            text.pack(side="left", fill="both", expand=True)
            self._label(text, title, font=("Leelawadee UI", 11, "bold"), fg=C["gold_light"]).pack(anchor="w")
            label = self._label(text, "ยังไม่เลือกกลุ่ม", fg=C["muted"], font=SMALL, wraplength=390, justify="left")
            label.pack(anchor="w", pady=(4, 0))
            text.bind("<Configure>", lambda e, target=label: target.configure(wraplength=max(130, e.width-4)))
            self.group_labels[purpose] = label
        self._label(form, "บันทึกกลุ่มเตรียมไว้สำหรับพนักงานคนนี้เท่านั้น\nสถานะ ผลเช็คชื่อ เวลา และการเตือนจริงยังใช้แหล่งข้อมูลเดิม",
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
        self._dirty.add(self.selected_name)
        self._capture_form()

    def _refresh_groups(self):
        for purpose, label in self.group_labels.items():
            group = self.groups.get(purpose)
            label.configure(text=f"{group['title']}\nID {group['id']}" if group else "ยังไม่เลือกกลุ่ม",
                            fg=C["text"] if group else C["muted"])

    def _clear_group(self, purpose):
        self.groups[purpose] = None
        self._changed()
        self._refresh_groups()
        self.feedback.set(f"ล้างกลุ่ม{PURPOSES[purpose]}ของ {self.selected_name} ในแบบร่าง")

    def _save_person(self):
        if self._target:
            try:
                valid_target = callable(self._can_save) and bool(self._can_save())
            except Exception:
                valid_target = False
            if not valid_target:
                self.feedback.set("รายชื่อหรือการเชื่อมต่อเปลี่ยนแล้ว กรุณาปิดหน้าต่างนี้และคลิกขวาเลือกพนักงานอีกครั้ง")
                return
        if not self.selected_name or self.department.get() not in DEPARTMENTS:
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
        if self.department.get() not in DEPARTMENTS:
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
        source_label = self._label(pane, f"กลุ่มที่แอดมินเพิ่มไว้สำหรับ {department} · {PURPOSES[purpose]}", fg=C["muted"], font=SMALL,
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
        tree = ttk.Treeview(pane, columns=("title", "id", "account"), show="headings", selectmode="browse", style="PersonPreview.Treeview")
        for column, title, width in (("title", "ชื่อกลุ่ม", 350), ("id", "รหัสกลุ่ม", 155), ("account", "บัญชี", 120)):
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
            catalog = self.store.registered_groups(department=department, purpose=purpose)
            account_labels = ["ทุกบัญชี"] + list(dict.fromkeys(str(g.get("account_label", "บัญชีในเครื่อง")) for g in catalog))
            accounts_combo.configure(values=account_labels)
            if account.get() not in account_labels:
                account.set("ทุกบัญชี")
            source_label.configure(text=f"{department} · {PURPOSES[purpose]} · เพิ่มไว้แล้ว {len(catalog)} กลุ่ม"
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
                tree.insert("", "end", iid=iid, values=(group.get("title", ""), group.get("id", ""), label))
        def choose():
            selection = tree.selection()
            if not selection:
                return
            if self.selected_name != name or self.department.get() != department:
                messagebox.showinfo("เลือกพนักงานใหม่แล้ว", "กรุณาเปิดเลือกกลุ่มจากพนักงานที่ต้องการอีกครั้ง", parent=dialog)
                dialog.destroy()
                return
            group = rows[selection[0]]
            self.groups[purpose] = {key: str(group.get(key, "")) for key in ("id", "title", "account_id")}
            self._changed()
            self._refresh_groups()
            self.feedback.set(f"เลือกกลุ่ม{PURPOSES[purpose]}ให้ {name} แล้ว · กดบันทึกเฉพาะคนนี้เพื่อเก็บแบบร่าง")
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
