# -*- coding: utf-8 -*-
"""Pick one Telegram account by hand when the employee name alone does not settle it.

It only passes the chosen row on: the owner window asks for confirmation and binds it.
"""
import re
import tkinter as tk
from tkinter import ttk
import unicodedata

from theme import C

SMALL = ("Leelawadee UI", 10)
COLUMNS = (("username", "ชื่อใน Telegram", 400), ("photo", "ส่งรูปล่าสุด", 130), ("activity", "กดบอทล่าสุด", 130))

_HOURS = re.compile(r"\d{1,2}[.:]\d{2}\W+\d{1,2}[.:]\d{2}(\s*น)?\W*$")


def _words(text):
    # Thai vowels and tone marks are characters of their own (category Mn) but belong to their letter.
    # The invisible selector after an emoji is in that category too and belongs to no word.
    return "".join(ch if ch.isalnum() or (unicodedata.category(ch) in ("Mn", "Mc") and not "\ufe00" <= ch <= "\ufe0f")
                   else " " for ch in text).split()


def name_hit(text, username):
    """Does the typed text fit a listed name, whatever dashes, spaces, hours or styled letters either one has?"""
    text, name = (unicodedata.normalize("NFKC", value).casefold().strip() for value in (text, username))
    if text in name:
        return True
    typed, shown = (_words(_HOURS.sub("", value)) or _words(value) for value in (text, name))
    if not typed or not shown:
        return False
    whole = _words(name)  # Hours that are typed only in part still follow the name.
    return (all(word in name for word in typed) or set(shown) <= set(typed)
            or any("".join(whole[start:]).startswith("".join(typed)) for start in range(len(shown))))


class AccountPicker(tk.Toplevel):
    def __init__(self, owner, person, use, search):
        super().__init__(owner)
        self._use, self._search = use, search
        self._rows, self._busy, self._hint = [], False, ""
        self.query, self.note = tk.StringVar(self), tk.StringVar(self)
        self.title(f"เลือกบัญชี Telegram · {person}")
        self.configure(bg=C["bg"])
        self.geometry(f"790x560+{owner.winfo_x()+100}+{owner.winfo_y()+90}")
        self.minsize(640, 440)
        self.transient(owner)
        pane = tk.Frame(self, bg=C["bg"], padx=20, pady=16)
        pane.pack(fill="both", expand=True)
        tk.Label(pane, text=f"{person}  /  เลือกบัญชี Telegram เอง", font=("Leelawadee UI", 16, "bold"),
                 bg=C["bg"], fg=C["gold_light"]).pack(anchor="w")
        tk.Label(pane, text=("แสดงเฉพาะบัญชีที่ส่งรูปหรือกดบอทในกลุ่มที่เลือกภายใน 3 วัน\n"
                             "ถ้าค้นด้วยชื่อใน Telegram แล้วไม่เจอ ให้พนักงานส่งรูปหรือกดบอทในกลุ่มก่อน แล้วกด ‘ลองเชื่อมใหม่’"),
                 font=SMALL, bg=C["bg"], fg=C["muted"], justify="left").pack(anchor="w", pady=(5, 10))
        actions = tk.Frame(pane, bg=C["bg"])
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.use_button = self._button(actions, f"ใช้บัญชีนี้กับ {person}", self.choose, primary=True)
        self.use_button.pack(side="right")
        self._button(actions, "ปิด", self.destroy).pack(side="right", padx=(0, 10))
        message = tk.Label(pane, textvariable=self.note, font=SMALL, bg=C["bg"], fg=C["gold_light"], justify="left")
        message.pack(side="bottom", anchor="w", pady=(10, 0))
        pane.bind("<Configure>", lambda event: message.configure(wraplength=event.width - 40))  # Inside the padding.
        row = tk.Frame(pane, bg=C["bg"])
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text="ค้นชื่อ", font=SMALL, bg=C["bg"], fg=C["text"]).pack(side="left", padx=(0, 8))
        self.search_button = self._button(row, "ค้นในกลุ่ม", self._search_groups)
        self._entry = tk.Entry(row, textvariable=self.query, font=("Leelawadee UI", 11), bg=C["field"], fg=C["text"],
                               insertbackground=C["gold_light"], relief="flat", highlightthickness=1,
                               highlightbackground=C["muted"], highlightcolor=C["gold"])
        self._entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.tree = ttk.Treeview(pane, columns=tuple(column[0] for column in COLUMNS), show="headings",
                                 selectmode="browse", style="PersonPreview.Treeview")
        for key, title, width in COLUMNS:
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, width=width, minwidth=70)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _event: self.choose())
        self.query.trace_add("write", self._typed)
        self._entry.focus_set()

    @staticmethod
    def _button(parent, text, command, primary=False):
        return tk.Button(parent, text=text, command=command, font=("Leelawadee UI", 10, "bold"),
                         bg=C["gold"] if primary else C["card"], fg=C["bg"] if primary else C["text"],
                         activebackground=C["gold_light"] if primary else C["blue"],
                         activeforeground=C["bg"] if primary else "white", relief="flat", bd=0,
                         padx=14, pady=8, cursor="hand2")

    def show(self, rows, limited=False, busy=False, note=""):
        """Follow the owner window: its current list, whether it is working, and its last message."""
        self._busy = busy
        if rows != self._rows:  # An unchanged list keeps the admin's selection and scroll position.
            self._rows = rows
            self._render()
        self._hint = (f"แสดงได้ {len(rows)} บัญชีแรก · ถ้าไม่เจอ ให้พิมพ์แค่ชื่อ ไม่ต้องใส่แผนก แล้วกด ‘ค้นในกลุ่ม’"
                      if limited else f"มี {len(rows)} บัญชี · ถ้าค้นไม่เจอ ให้พิมพ์แค่ชื่อ ไม่ต้องใส่แผนก")
        self.note.set(note or self._hint)
        if limited:
            self.search_button.pack(side="right", padx=(8, 0), before=self._entry)
        else:
            self.search_button.pack_forget()
        for button in (self.use_button, self.search_button):
            button.configure(state="disabled" if busy else "normal")

    def _typed(self, *_args):
        self._render()
        if not self._busy:
            self.note.set(self._hint)

    def _wanted(self):
        # A pasted name can carry characters nobody sees; the reader drops them from every name it lists.
        return "".join(ch for ch in self.query.get() if ch.isprintable())[:256]  # No name is longer.

    def _render(self):
        wanted = self._wanted()
        self.tree.delete(*self.tree.get_children())
        for row in self._rows:
            if name_hit(wanted, row["username"]):
                self.tree.insert("", "end", iid=row["user_id"],
                                 values=(row["username"], row["photo"] or "–", row["activity"] or "–"))

    def _search_groups(self):
        if self._wanted().strip():
            self._search(self._wanted())
        else:
            self.note.set("พิมพ์ชื่อที่ต้องการค้นก่อน")

    def choose(self):
        if self._busy:
            return
        selection = self.tree.selection()
        if not selection:
            self.note.set("เลือกบัญชีจากรายการก่อน")
            return
        self._use(next(row for row in self._rows if row["user_id"] == selection[0]), parent=self)
