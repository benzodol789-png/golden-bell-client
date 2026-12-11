# -*- coding: utf-8 -*-
"""Admin-owned Telegram account and prepared group options; readers stay unchanged."""
from datetime import datetime, timedelta, timezone
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from admin_groups_store import DEPARTMENTS
from theme import C

PURPOSES = {"เช็คชื่อรอบ 1–3": "attendance", "กิจกรรม / กลับที่นั่ง": "activity"}
FONT = ("Leelawadee UI", 11)
SMALL = ("Leelawadee UI", 10)
_windows = {}


def accept_catalog(store, payload):
    """Accept fresh successful reads only; this never registers any group."""
    if not isinstance(payload, dict) or payload.get("source") != "live":
        return False
    accounts, groups = payload.get("accounts"), payload.get("groups")
    if not isinstance(accounts, list) or not isinstance(groups, list):
        return False
    clean_accounts = [{"id": str(a["id"]), "label": str(a["label"]), "status": "connected"}
                      for a in accounts if isinstance(a, dict) and a.get("id") and a.get("label")]
    if not clean_accounts:
        return False
    labels = {a["id"]: a["label"] for a in clean_accounts}
    clean_groups, seen = [], set()
    for group in groups:
        if not isinstance(group, dict) or not group.get("id") or not group.get("title"):
            continue
        account_id = str(group.get("account_id", ""))
        if account_id not in labels:
            continue
        key = (str(group["id"]), account_id)
        if key in seen:
            continue
        seen.add(key)
        clean_groups.append({"id": key[0], "title": str(group["title"]), "account_id": account_id,
                             "account_label": labels[account_id]})
    store.catalog = clean_groups
    store.accounts = clean_accounts
    store.catalog_is_demo = False
    store.catalog_is_live = True
    try:
        captured = datetime.fromisoformat(str(payload.get("captured_at", "")).replace("Z", "+00:00"))
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=timezone.utc)
    except ValueError:
        captured = datetime.now(timezone.utc)
    local_time = captured.astimezone(timezone(timedelta(hours=7))).strftime("%H:%M:%S")
    store.catalog_updated_at = f"อ่านจาก Telegram ครั้งนี้ · {local_time} น."
    return True


def open_registry(root, store=None):
    from admin_groups_preview import get_shared_store
    app_root = root._root()
    store = store or get_shared_store(app_root)
    key = (app_root, id(store))
    old = _windows.get(key)
    if old is not None and old.winfo_exists():
        old.deiconify()
        old.lift()
        return old
    window = GroupRegistry(app_root, store)
    _windows[key] = window
    def forget(event):
        if event.widget is window and _windows.get(key) is window:
            _windows.pop(key, None)
    window.bind("<Destroy>", forget, add="+")
    return window


class GroupRegistry(tk.Toplevel):
    def __init__(self, root, store):
        super().__init__(root)
        self.store = store
        self.title("บัญชี Telegram และกลุ่มที่เตรียมไว้")
        self.configure(bg=C["bg"])
        self.geometry(f"{min(1100, self.winfo_screenwidth()-50)}x{min(740, self.winfo_screenheight()-85)}+30+35")
        self.minsize(930, 620)
        self.query = tk.StringVar()
        self.department = tk.StringVar(value=DEPARTMENTS[0])
        self.purpose = tk.StringVar(value=next(iter(PURPOSES)))
        self.feedback = tk.StringVar(value="เข้าสู่บัญชี Telegram ของแอดมิน แล้วเลือกกลุ่มที่จะเพิ่มให้โปรแกรม")
        self._available_rows = {}
        self._registered_rows = {}
        self._styles()
        header = tk.Frame(self, bg=C["panel"], padx=22, pady=16)
        header.pack(fill="x")
        self._button(header, "เข้าสู่ระบบ / โหลดกลุ่ม Telegram", self._connect, primary=True).pack(side="right", padx=(15, 0))
        self._label(header, "บัญชี Telegram และกลุ่มที่เตรียมไว้", font=("Leelawadee UI", 18, "bold"), fg=C["gold_light"]).pack(anchor="w")
        self.account_label = self._label(header, "ยังไม่ได้โหลดกลุ่มจากบัญชีแอดมินในครั้งนี้", fg=C["muted"], font=SMALL)
        self.account_label.pack(anchor="w", pady=(6, 0))
        notice = tk.Frame(self, bg="#26321F", padx=22, pady=9)
        notice.pack(fill="x")
        self._label(notice, "การตั้งค่าเตรียมไว้ ยังไม่เปลี่ยนแหล่งข้อมูลจริง • ONLINE ยังใช้ตัวอ่านเดิม กลุ่มที่เพิ่มเป็นช่องทางสำรอง",
                    fg="#D7EAB8", font=SMALL).pack(anchor="w")
        footer = tk.Frame(self, bg=C["panel"], padx=20, pady=12)
        footer.pack(side="bottom", fill="x")
        self._button(footer, "ปิดหน้าต่าง", self.destroy).pack(side="right", padx=(10, 0))
        self._label(footer, textvariable=self.feedback, fg=C["muted"], font=SMALL, wraplength=850, justify="left").pack(side="left", fill="x", expand=True)
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=18, pady=18)
        body.columnconfigure(0, weight=1, uniform="registry")
        body.columnconfigure(1, weight=1, uniform="registry")
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["panel"], padx=14, pady=14)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(body, bg=C["panel"], padx=14, pady=14)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self._available_panel(left)
        self._registered_panel(right)
        self.query.trace_add("write", lambda *_: self._render_available())
        self._render_available()
        self._render_registered()

    def _styles(self):
        style = ttk.Style(self)
        style.configure("GroupRegistry.Treeview", background=C["field"], fieldbackground=C["field"],
                        foreground=C["text"], rowheight=37, font=SMALL, borderwidth=0)
        style.configure("GroupRegistry.Treeview.Heading", background=C["panel"], foreground=C["gold_light"],
                        font=("Leelawadee UI", 10, "bold"), relief="flat")
        style.map("GroupRegistry.Treeview", background=[("selected", C["blue"])], foreground=[("selected", "white")])
        style.configure("GroupRegistry.TCombobox", fieldbackground=C["field"], background=C["panel"],
                        foreground=C["text"], arrowcolor=C["gold_light"], padding=5)
        style.map("GroupRegistry.TCombobox", fieldbackground=[("readonly", C["field"])],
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
                      activeforeground=C["bg"] if primary else "white", disabledforeground=C["muted"],
                      relief="flat", bd=0, padx=14, pady=9, cursor="hand2")
        values.update(kwargs)
        return tk.Button(parent, **values)

    def _tree(self, parent, columns):
        frame = tk.Frame(parent, bg=C["panel"])
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=tuple(c[0] for c in columns), show="headings", selectmode="browse", style="GroupRegistry.Treeview")
        for key, title, width in columns:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, minwidth=70)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        return tree

    def _available_panel(self, parent):
        self._label(parent, "1  เลือกกลุ่มจาก Telegram", font=("Leelawadee UI", 13, "bold"), fg=C["gold_light"]).pack(anchor="w")
        source_row = tk.Frame(parent, bg=C["panel"])
        source_row.pack(fill="x", pady=(5, 12))
        self.refresh_button = self._button(source_row, "↻ รีเฟรชรายชื่อกลุ่ม", self._refresh, padx=10, pady=5)
        self.refresh_button.pack(side="right", padx=(10, 0))
        self.source_label = self._label(source_row, "", fg=C["muted"], font=SMALL, wraplength=330, justify="left")
        self.source_label.pack(side="left", fill="x", expand=True)
        entry = tk.Entry(parent, textvariable=self.query, font=FONT, bg=C["field"], fg=C["text"],
                         insertbackground=C["gold_light"], relief="flat", highlightthickness=1,
                         highlightbackground=C["muted"])
        self._label(parent, "ค้นชื่อกลุ่ม / ID", font=SMALL, fg=C["muted"]).pack(anchor="w", pady=(0, 5))
        entry.pack(fill="x", ipady=7, pady=(0, 12))
        form = tk.Frame(parent, bg=C["panel"])
        form.pack(side="bottom", fill="x", pady=(12, 0))
        self._label(form, "แผนก", font=SMALL).grid(row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        self.department_combo = ttk.Combobox(form, textvariable=self.department, values=self.store.departments(),
                                             state="readonly", font=SMALL, style="GroupRegistry.TCombobox")
        self.department_combo.grid(row=0, column=1, sticky="ew", pady=4)
        self._button(form, "+ แผนก", self._add_department, padx=10, pady=4).grid(row=0, column=2, sticky="ew", padx=(8, 0), pady=4)
        self._button(form, "ลบแผนก", self._remove_department, padx=10, pady=4).grid(row=0, column=3, sticky="ew", padx=(6, 0), pady=4)
        self._label(form, "ใช้สำหรับ", font=SMALL).grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Combobox(form, textvariable=self.purpose, values=list(PURPOSES), state="readonly", font=SMALL,
                     style="GroupRegistry.TCombobox").grid(row=1, column=1, sticky="ew", pady=4)
        form.columnconfigure(1, weight=1)
        self.add_button = self._button(form, "+ เพิ่มกลุ่มเป็นตัวเลือกในโปรแกรม", self._add, primary=True)
        self.add_button.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self.available_tree = self._tree(parent, (("title", "ชื่อกลุ่ม", 275), ("id", "ID", 145)))

    def _registered_panel(self, parent):
        self._label(parent, "2  กลุ่มที่เพิ่มให้โปรแกรมแล้ว", font=("Leelawadee UI", 13, "bold"), fg=C["gold_light"]).pack(anchor="w")
        self._label(parent, "ใช้เป็นตัวเลือกตอนคลิกขวาพนักงาน\nการเพิ่มกลุ่มยังไม่จับคู่หรือย้ายพนักงานคนใด", fg=C["muted"],
                    font=SMALL, wraplength=450, justify="left").pack(anchor="w", pady=(5, 12))
        self._button(parent, "นำกลุ่มที่เลือกออกจากตัวเลือก", self._remove).pack(side="bottom", fill="x", pady=(12, 0))
        self.registered_tree = self._tree(parent, (("title", "กลุ่ม", 225), ("department", "แผนก", 120), ("purpose", "ประเภท", 100)))

    def _render_available(self):
        self.available_tree.delete(*self.available_tree.get_children())
        self._available_rows.clear()
        live = bool(getattr(self.store, "catalog_is_live", False))
        self.add_button.configure(state="normal" if live else "disabled")
        label = getattr(self.store, "catalog_updated_at", "ยังไม่ได้อ่าน Telegram")
        self.source_label.configure(text=label if live else "ล็อกอิน Telegram เพื่อแสดงกลุ่มของบัญชีแอดมิน", fg=C["green"] if live else C["amber"])
        if live:
            self.account_label.configure(text="บัญชีแอดมิน: " + ", ".join(a.get("label", "") for a in self.store.accounts), fg=C["green"])
        else:
            self.account_label.configure(text="ยังไม่ได้โหลดกลุ่มจากบัญชีแอดมินในครั้งนี้", fg=C["muted"])
            return
        for index, group in enumerate(getattr(self.store, "catalog", [])):
            if self.query.get().strip().casefold() not in f"{group.get('title', '')} {group.get('id', '')}".casefold():
                continue
            iid = f"available-{index}"
            self._available_rows[iid] = group
            self.available_tree.insert("", "end", iid=iid, values=(group.get("title", ""), group.get("id", "")))

    def _render_registered(self):
        self.registered_tree.delete(*self.registered_tree.get_children())
        self._registered_rows.clear()
        for index, group in enumerate(self.store.registered_groups()):
            purpose = next((label for label, value in PURPOSES.items() if value == group.get("purpose")), group.get("purpose", ""))
            iid = f"registered-{index}"
            self._registered_rows[iid] = group
            self.registered_tree.insert("", "end", iid=iid, values=(group.get("title", ""), group.get("department", ""), purpose))

    def _connect(self):
        try:
            from telegram_admin import open_connection
            window = open_connection(self, on_catalog=self._on_catalog)
            window.start()
            return window
        except Exception:
            messagebox.showerror("เปิด Telegram ไม่สำเร็จ", "ไม่สามารถเปิดหน้าบัญชี Telegram ได้ กรุณาลองใหม่", parent=self)

    def _on_catalog(self, payload):
        if not self.winfo_exists():
            return
        if not accept_catalog(self.store, payload):
            self.feedback.set("ยังไม่ได้รับรายการกลุ่มจากบัญชีแอดมินที่ยืนยันแล้ว กรุณาลองโหลดใหม่")
            return
        try:
            renamed = self.store.sync_group_titles()
        except Exception:
            renamed = None
        self._render_available()
        message = f"โหลดแล้ว {len(self.store.catalog)} กลุ่ม · เลือกกลุ่ม แผนก และประเภท แล้วกดเพิ่ม"
        if renamed:
            self._registered_changed()
            message = f"โหลดแล้ว {len(self.store.catalog)} กลุ่ม · อัปเดตชื่อกลุ่มที่เปลี่ยน {renamed} รายการ"
        elif renamed is None:
            message += " · อัปเดตชื่อกลุ่มที่บันทึกไว้ไม่สำเร็จ"
        self.feedback.set(message)

    def _refresh(self):
        """Read the admin's Telegram groups again; renamed saved groups follow by ID."""
        self.feedback.set("กำลังอ่านรายชื่อกลุ่มจาก Telegram ใหม่…")
        return self._connect()

    def _set_departments(self, selected=None):
        values = self.store.departments()
        self.department_combo.configure(values=values)
        self.department.set(selected if selected in values else values[0])
        from admin_groups_preview import refresh_department_choices
        refresh_department_choices(self.store)

    def _add_department(self):
        name = simpledialog.askstring("เพิ่มแผนก", "ชื่อแผนกใหม่", parent=self)
        if name is None:
            return
        try:
            name = self.store.add_department(name)
        except ValueError as error:
            messagebox.showerror("เพิ่มแผนกไม่ได้", str(error), parent=self)
            return
        except Exception:
            messagebox.showerror("บันทึกไม่ได้", "ไม่สามารถบันทึกแผนกในเครื่องนี้ได้", parent=self)
            return
        self._set_departments(name)
        self.feedback.set(f"เพิ่มแผนก {name} แล้ว · เลือกกลุ่มแล้วกดเพิ่มให้แผนกนี้ได้เลย")

    def _remove_department(self):
        name = self.department.get()
        if not messagebox.askyesno("ลบแผนก", f"ลบแผนก {name} ออกจากตัวเลือก?", parent=self):
            return
        try:
            removed = self.store.remove_department(name)
        except ValueError as error:
            messagebox.showerror("ลบแผนกไม่ได้", str(error), parent=self)
            return
        except Exception:
            messagebox.showerror("บันทึกไม่ได้", "ไม่สามารถบันทึกแผนกในเครื่องนี้ได้", parent=self)
            return
        self._set_departments()
        self.feedback.set(f"ลบแผนก {name} แล้ว" if removed else "ไม่พบแผนกนี้")

    def _add(self):
        if not getattr(self.store, "catalog_is_live", False):
            self.feedback.set("กรุณาเข้าสู่บัญชี Telegram ของแอดมินและโหลดกลุ่มก่อนเพิ่ม")
            return
        selection = self.available_tree.selection()
        if not selection:
            self.feedback.set("เลือกกลุ่มจากรายการด้านซ้ายก่อน")
            return
        group = self._available_rows[selection[0]]
        try:
            self.store.register_group(group, self.department.get(), PURPOSES[self.purpose.get()])
        except ValueError as error:
            messagebox.showerror("เพิ่มกลุ่มไม่ได้", str(error), parent=self)
            return
        except Exception:
            messagebox.showerror("บันทึกไม่ได้", "ไม่สามารถบันทึกตัวเลือกกลุ่มในเครื่องนี้ได้", parent=self)
            return
        self._registered_changed()
        self.feedback.set("เพิ่มกลุ่มเป็นตัวเลือกแล้ว · ยังไม่ได้จับคู่หรือเปลี่ยนพนักงานคนใด")

    def _remove(self):
        selection = self.registered_tree.selection()
        if not selection:
            self.feedback.set("เลือกกลุ่มที่เพิ่มแล้วจากรายการด้านขวาก่อน")
            return
        group = self._registered_rows[selection[0]]
        try:
            self.store.remove_registered_group(group["id"], group["department"], group["purpose"])
        except ValueError as error:
            messagebox.showerror("นำกลุ่มออกไม่ได้", str(error), parent=self)
            return
        except Exception:
            messagebox.showerror("บันทึกไม่ได้", "ไม่สามารถบันทึกตัวเลือกกลุ่มในเครื่องนี้ได้", parent=self)
            return
        self._registered_changed()
        self.feedback.set("นำกลุ่มออกจากตัวเลือกแล้ว · ไม่ได้ออกจากกลุ่ม Telegram")

    def _registered_changed(self):
        self._render_registered()
        from admin_groups_preview import refresh_registered_windows
        refresh_registered_windows(self.store)
