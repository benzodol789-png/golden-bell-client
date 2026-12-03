# -*- coding: utf-8 -*-
# 🔔 กระดิ่งทอง มรณะ — โปรแกรมแอดมิน
import csv
import math
import ctypes
import os
import re
import socket
import sys
import threading
import time
import tkinter as tk
import zipfile
from tkinter import ttk, messagebox, filedialog

import socketio

import prefs    # 💾 เก็บค่าที่ผู้ใช้เลือกไว้ (การเรียงห้อง ฯลฯ)
import theme    # 🎨 ระบบธีม มืด/สว่าง
import updater  # 🔄 ระบบอัพเดทโปรแกรมจาก GitHub Releases
import tray     # ถาดไอคอนแอดมิน; ไม่ตั้งเปิดอัตโนมัติหรือสร้าง mutex

updater.cleanup_old()  # ลบไฟล์ .old ที่ค้างจากการอัพเดทรอบก่อน

START_HIDDEN = "--tray" in sys.argv[1:]

APP_NAME = "กระดิ่งทอง มรณะ"


# ========== หาไฟล์ที่ bundle มากับ .exe ==========
def resource_path(filename):
    # ตอนรันเป็น .exe ไฟล์ asset อยู่ที่ root ของ bundle (_MEIPASS) / ตอน dev อยู่ในโฟลเดอร์ assets
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    return os.path.join(base, filename)


def app_dir():
    # โฟลเดอร์ของ .exe (ตอน build) หรือของสคริปต์ — ไม่พึ่ง working directory
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# ========== อ่านที่อยู่เซิร์ฟเวอร์จากไฟล์ ถ้ามี ==========
def get_server_address():
    addr_file = os.path.join(app_dir(), "server_address.txt")
    if os.path.exists(addr_file):
        try:
            with open(addr_file, "r", encoding="utf-8") as f:
                addr = f.read().strip()
                if ":" in addr:
                    ip, port = addr.split(":")
                    return ip, int(port)
        except:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(3)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip, 5000
    except:
        return "127.0.0.1", 5000


MY_IP, PORT = get_server_address()
SERVER_URLS_TO_TRY = [
    f"http://127.0.0.1:{PORT}",
    f"http://localhost:{PORT}",
    f"http://{MY_IP}:{PORT}",
]

SERVER_DOMAIN = "goldenbell.jed89.com"  # ☁️ โดเมนถาวร (custom domain บน Railway)
ACCESS_CODE = "ODOL-2569"  # รหัสเข้าระบบ — ต้องตรงกับเซิร์ฟเวอร์


def pinned_address():
    # ✅ ถ้ามีไฟล์ "เซิร์ฟเวอร์.txt" วางข้าง .exe (มาในชุด .zip) → ใช้ที่อยู่นั้นก่อนเสมอ
    #    ทำให้ต่อเซิร์ฟเวอร์ติดทันที ไม่ต้องเดา แก้ปัญหา "ไม่เจอเซิร์ฟ"
    #    ✅ บั๊ก #5 แก้: ใช้ encoding="utf-8-sig" เพื่อขจัด BOM ที่ Notepad บันทึกไว้
    for fn in ("เซิร์ฟเวอร์.txt", "server.txt", "server_url.txt"):
        path = os.path.join(app_dir(), fn)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#"):
                            return line
            except Exception:
                pass
    return ""


PINNED = pinned_address()


def normalize_target(text):
    # ช่องที่อยู่รับได้ทั้ง IP ("192.168.1.109"), IP:พอร์ต, ชื่อเครื่อง, หรือลิงก์/โดเมน
    text = text.strip().rstrip("/")
    if not text:
        return ""
    if "://" in text:
        return text
    if ":" in text:
        return f"http://{text}"  # ระบุพอร์ตเอง = เซิร์ฟเวอร์ในวงแลน (http)
    if "." in text and any(ch.isalpha() for ch in text):
        return f"https://{text}"  # โดเมนอินเทอร์เน็ต
    return f"http://{text}:{PORT}"  # IP หรือชื่อเครื่องในวงแลน


DISCOVERY_PORT = 5001


def discover_servers(wait=1.0):
    # ✅ broadcast หาเซิร์ฟเวอร์ในวง LAN — IP ที่ตอบกลับคือเส้นทางที่คุยกันได้จริง
    # (แก้ปัญหาเครื่องเซิร์ฟเวอร์มีหลายการ์ดแลน/VPN แล้วประกาศ IP ผิดตัว)
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.35)
        for _ in range(2):
            try:
                s.sendto(b"ODOL_DISCOVER", ("255.255.255.255", DISCOVERY_PORT))
                s.sendto(b"ODOL_DISCOVER", ("127.0.0.1", DISCOVERY_PORT))
            except OSError:
                pass
            end = time.time() + wait / 2
            while time.time() < end:
                try:
                    data, addr = s.recvfrom(64)
                    if data == b"ODOL_HERE" and addr[0] not in found:
                        found.append(addr[0])
                except OSError:
                    break
        s.close()
    except Exception:
        pass
    return found

# ========== เสียงแจ้งเตือน (MCI ของ Windows — เล่น mp3 ได้โดยไม่ต้องลงอะไรเพิ่ม) ==========
_sound_ready = False


def init_sound():
    global _sound_ready
    try:
        path = resource_path("alert_thai.mp3")
        if os.path.exists(path):
            ret = ctypes.windll.winmm.mciSendStringW(
                f'open "{path}" type mpegvideo alias odol_alert', None, 0, None
            )
            _sound_ready = ret == 0  # MCI แจ้งพลาดผ่านค่าที่คืน ไม่ใช่ exception
    except:
        pass


def play_alert():
    try:
        if _sound_ready:
            ctypes.windll.winmm.mciSendStringW("play odol_alert from 0", None, 0, None)
        else:
            ctypes.windll.user32.MessageBeep(0x30)  # เสียงระบบสำรอง — ต้องมีเสียงทุกครั้ง
    except:
        pass


# ========== ธีมสี — มืด น้ำเงิน ขอบทอง หรูหรา ==========
theme.init(theme.load_saved())  # โหลดธีมที่ผู้ใช้เลือกไว้ก่อนสร้างหน้าต่าง
C = theme.C  # ชุดสีปัจจุบัน — เปลี่ยนค่าในตัวเองเมื่อสลับธีม

F_TITLE = ("Segoe UI", 20, "bold")
F_HEAD = ("Segoe UI", 15, "bold")
F_NORMAL = ("Segoe UI", 12)
F_BOLD = ("Segoe UI", 12, "bold")
F_SMALL = ("Segoe UI", 10)


def round_points(x1, y1, x2, y2, r):
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


class GoldButton(tk.Canvas):
    """ปุ่มขอบมน มีเงาให้ความรู้สึกมีมิติ กดแล้วยุบตัวลง"""

    _all = []  # ปุ่มทุกตัวที่สร้างไว้ — ใช้ทาสีใหม่ตอนสลับธีม

    def __init__(self, master, text, command=None, w=190, h=46, kind="blue",
                 font=F_BOLD, bg=None):
        super().__init__(master, width=w, height=h + 4, bg=bg or master["bg"],
                         highlightthickness=0, bd=0, cursor="hand2")
        self.command = command
        self.kind = kind
        self.k = theme.BUTTON_KINDS[kind]
        self.w, self.h = w, h
        r = h // 2 - 4
        self.create_polygon(round_points(3, 7, w - 3, h + 1, r),
                            smooth=True, fill=C["shadow"], outline="")
        self.body = self.create_polygon(round_points(3, 3, w - 3, h - 3, r),
                                        smooth=True, fill=self.k["fill"],
                                        outline=self.k["outline"], width=1.5)
        self.label = self.create_text(w // 2, h // 2, text=text, font=font, fill=self.k["fg"])
        self.bind("<Enter>", lambda e: self.itemconfig(self.body, fill=self.k["hover"]))
        self.bind("<Leave>", lambda e: self._reset())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        GoldButton._all.append(self)

    def restyle(self):
        # ทาสีใหม่ตามธีมปัจจุบัน (Canvas วาดเอง ระบบธีมจึงเปลี่ยนให้ไม่ได้)
        self.k = theme.BUTTON_KINDS[self.kind]
        self.itemconfig(self.body, fill=self.k["fill"], outline=self.k["outline"])
        self.itemconfig(self.label, fill=self.k["fg"])
        try:
            self.configure(bg=self.master["bg"])
        except Exception:
            pass

    def _reset(self):
        self.itemconfig(self.body, fill=self.k["fill"])
        self.moveto(self.body, 3, 3)
        self.coords(self.label, self.w // 2, self.h // 2)

    def _press(self, _):
        self.moveto(self.body, 3, 6)
        self.coords(self.label, self.w // 2, self.h // 2 + 3)

    def _release(self, e):
        self._reset()
        if 0 <= e.x <= self.w and 0 <= e.y <= self.h and self.command:
            self.command()


class RoundedCard(tk.Canvas):
    """การ์ดขอบมน ขอบทอง — วางวิดเจ็ตลูกใน .inner"""

    def __init__(self, master, w, h, fill=None, bg=None):
        super().__init__(master, width=w, height=h, bg=bg or master["bg"],
                         highlightthickness=0, bd=0)
        fill = fill or C["card"]
        self.shadow = self.create_polygon(round_points(4, 8, w - 2, h - 1, 18),
                                          smooth=True, fill=C["shadow"], outline="")
        self.body = self.create_polygon(round_points(2, 2, w - 4, h - 5, 18),
                                        smooth=True, fill=fill, outline=C["gold"], width=1.5)
        self.inner = tk.Frame(self, bg=fill)
        self.win = self.create_window(w // 2, h // 2 - 1, window=self.inner,
                                      width=w - 44, height=h - 44)
        # วาดกรอบใหม่ตามขนาดจริง — การ์ดที่ pack แบบยืดได้จะขยาย/หดตามหน้าต่าง
        self.bind("<Configure>", self._resize)

    def _resize(self, e):
        w, h = e.width, e.height
        if w < 80 or h < 80:
            return
        self.coords(self.shadow, *round_points(4, 8, w - 2, h - 1, 18))
        self.coords(self.body, *round_points(2, 2, w - 4, h - 5, 18))
        self.coords(self.win, w // 2, h // 2 - 1)
        self.itemconfigure(self.win, width=w - 44, height=h - 44)


STATUS_TH = {
    "wait": ("⏳ ยังไม่เช็คชื่อ", "muted"),
    "pending": ("🔔 รอยืนยัน...", "amber"),
    "checked": ("✅ เข้างานแล้ว", "green"),
    "no_response": ("⌛ ไม่ตอบ", "amber"),  # เรียกครบ 10 นาทีแล้วไม่กดยืนยัน
}

# ========== หน้าต่างหลัก ==========
root = tk.Tk()
if START_HIDDEN:
    root.withdraw()
root.title(f"🔔 {APP_NAME} — แอดมิน")
root.resizable(True, True)  # ขนาดจริงคำนวณจากเนื้อหาใน refit()
root.configure(bg=C["bg"])

try:
    _icon = tk.PhotoImage(file=resource_path("logo_small.png"))
    root.iconphoto(True, _icon)
except:
    _icon = None

sio = socketio.Client(reconnection=True, reconnection_attempts=0, reconnection_delay=1)
shutdown_event = threading.Event()
state = {"connected": False, "room": None, "rooms": [], "members": [],
         "manual_ip": "", "last_url": "", "worker_running": False, "watchdog": False,
         "admin_name": "", "connection_generation": 0, "joined_generation": None,
         "join_target": None, "room_ready": False}  # ✅ เพิ่มชื่อแอดมิน

# ---------- ส่วนหัว ----------
header = tk.Frame(root, bg=C["panel"], height=86)
header.pack(fill="x")
header.pack_propagate(False)

if _icon is not None:
    # โลโก้กระดิ่งทองเส้นสีอ่อน — วางบนป้ายพื้นเข้มขอบทองให้เด่น
    logo_chip = tk.Canvas(header, width=66, height=62, bg=C["panel"],
                          highlightthickness=0, bd=0)
    logo_chip.pack(side="left", padx=(18, 10), pady=12)
    logo_chip.create_polygon(round_points(2, 2, 64, 60, 16), smooth=True,
                             fill="#0A1228", outline=C["gold"], width=2)
    logo_chip.create_image(33, 31, image=_icon)

_title_box = tk.Frame(header, bg=C["panel"])
_title_box.pack(side="left", padx=6)
tk.Label(_title_box, text=APP_NAME, font=F_TITLE, bg=C["panel"],
         fg=C["gold"]).pack(anchor="w", pady=(14, 0))
addr_label = tk.Label(_title_box, text="📍 กำลังค้นหาเซิร์ฟเวอร์อัตโนมัติ...",
                      font=F_SMALL, bg=C["panel"], fg=C["muted"])
addr_label.pack(anchor="w")

# ✅ เพิ่ม UI ชื่อแอดมิน ด้านขวา header เท่านั้น (IP ไปด้านล่าง)
admin_box = tk.Frame(header, bg=C["panel"])
admin_box.pack(side="right", padx=18, pady=12)

tk.Label(admin_box, text="🛡️ ชื่อแอดมิน", font=F_BOLD, bg=C["panel"],
         fg=C["gold"]).pack(anchor="e", pady=(0, 3))
# ✅ ใส่กรอบทองรอบช่อง — ของเดิมสีกลืนกับพื้นหลังจนไม่รู้ว่าเป็นช่องให้กรอก
admin_entry_frame = tk.Frame(admin_box, bg=C["gold"], padx=2, pady=2)
admin_entry_frame.pack(anchor="e")
admin_name_entry = tk.Entry(admin_entry_frame, font=F_BOLD, bg=C["field"],
                            fg=C["text"], insertbackground=C["gold"],
                            width=20, bd=0, relief="flat", justify="center")
admin_name_entry.pack(ipady=5, ipadx=4)

# ✅ ไม่ใส่ค่าเริ่มต้น — บังคับให้แอดมินพิมพ์ชื่อตัวเองก่อนเรียกเช็คชื่อ ประวัติจะได้บอกว่าใครกด
#    แต่ใส่ข้อความจางๆ บอกว่าต้องพิมพ์อะไร แล้วหายเองตอนคลิก
ADMIN_HINT = "พิมพ์ชื่อของคุณ"


def _hint_on():
    if not admin_name_entry.get():
        admin_name_entry.insert(0, ADMIN_HINT)
        admin_name_entry.config(fg=C["muted"])


def _hint_off(*_a):
    if admin_name_entry.get() == ADMIN_HINT:
        admin_name_entry.delete(0, "end")
    admin_name_entry.config(fg=C["text"])


def update_admin_name(*args):
    value = admin_name_entry.get().strip()
    state["admin_name"] = "" if value == ADMIN_HINT else value


admin_name_entry.bind("<FocusIn>", _hint_off)
admin_name_entry.bind("<FocusOut>", lambda e: (update_admin_name(), _hint_on()))
admin_name_entry.bind("<KeyRelease>", update_admin_name)
_hint_on()
update_admin_name()  # ตั้งค่าเบื้องต้น

tk.Frame(root, bg=C["gold"], height=2).pack(fill="x")

body = tk.Frame(root, bg=C["bg"])
body.pack(fill="both", expand=True)

status_label = tk.Label(root, text="", font=F_SMALL, bg=C["bg"], fg=C["muted"])
# จองที่ก่อนเนื้อหา (before=body) — หดหน้าต่างลงแล้วตารางหดแทน แถบล่างไม่หาย
status_label.pack(side="bottom", pady=(0, 6), before=body)


def set_status(txt, color=None):
    status_label.config(text=txt, fg=color or C["muted"])


# ✅ แถบเวอร์ชัน + ปุ่มอัพเดทโปรแกรม (แถวล่างสุด)
_update_bar = tk.Frame(root, bg=C["bg"])
_update_bar.pack(side="bottom", pady=(0, 2), before=body)
tk.Label(_update_bar, text=f"เวอร์ชัน {updater.APP_VERSION}", font=F_SMALL,
         bg=C["bg"], fg=C["muted"]).pack(side="left", padx=(0, 12))
update_btn = tk.Button(_update_bar, text="🔄 อัพเดทโปรแกรม", font=F_SMALL,
                       bg=C["bg"], fg=C["gold_light"], activebackground=C["bg"],
                       activeforeground=C["gold"], relief="flat", bd=0, cursor="hand2",
                       command=lambda: run_update())
update_btn.pack(side="left")


def run_update():
    update_btn.config(state="disabled")  # กันกดซ้ำระหว่างเช็ค/ดาวน์โหลด
    updater.start_update_flow(
        root, "golden-bell-admin.exe", set_status,
        ask_confirm=messagebox.askyesno,
        show_error=messagebox.showerror,
        show_info=messagebox.showinfo,
        on_finish=lambda: update_btn.config(state="normal"),
    )


# ✅ ปุ่มสลับธีม มืด/สว่าง — จำค่าที่เลือกไว้ให้เอง
def _theme_label():
    return "☀️ ธีมสว่าง" if theme.current() == "dark" else "🌙 ธีมมืด"


def toggle_theme():
    theme.apply(root, "light" if theme.current() == "dark" else "dark")
    theme_btn.config(text=_theme_label())
    refit()


theme_btn = tk.Button(_update_bar, text="", font=F_SMALL, bg=C["bg"], fg=C["muted"],
                      activebackground=C["bg"], activeforeground=C["gold"],
                      relief="flat", bd=0, cursor="hand2", command=lambda: toggle_theme())
theme_btn.pack(side="left", padx=(14, 0))
theme_btn.config(text=_theme_label())


def _restyle_tables():
    # ttk เปลี่ยนสีผ่าน style เท่านั้น — ต้องตั้งใหม่ทุกครั้งที่สลับธีม
    style.configure("Odol.Treeview", background=C["card_dark"], fieldbackground=C["card_dark"],
                    foreground=C["text"])
    style.configure("Odol.Treeview.Heading", background=C["card_dark"], foreground=C["gold_light"])
    style.map("Odol.Treeview", background=[("selected", C["blue_hover"])])
    style.map("Odol.Treeview.Heading", background=[("active", C["card_dark"])])


theme.on_change(_restyle_tables)
theme.on_change(lambda: [b.restyle() for b in GoldButton._all])


# ---------- สไตล์ตาราง ----------
style = ttk.Style()
style.theme_use("clam")
style.configure("Odol.Treeview", background=C["card_dark"], fieldbackground=C["card_dark"],
                foreground=C["text"], rowheight=40, font=F_NORMAL, borderwidth=0)
style.configure("Odol.Treeview.Heading", background="#0A1228", foreground=C["gold_light"],
                font=F_BOLD, borderwidth=0, relief="flat")
style.map("Odol.Treeview", background=[("selected", C["blue_hover"])],
          foreground=[("selected", "#FFFFFF")])
style.map("Odol.Treeview.Heading", background=[("active", "#0A1228")])

# ========== หน้ารายชื่อห้อง (ล็อบบี้) ==========
lobby = tk.Frame(body, bg=C["bg"])

lobby_card = RoundedCard(lobby, 860, 350)
lobby_card.pack(fill="both", expand=True, padx=24, pady=(18, 6))  # ยืด-หดตามหน้าต่าง
tk.Label(lobby_card.inner, text="🏠 ห้องทั้งหมดในระบบ", font=F_HEAD,
         bg=C["card"], fg=C["gold_light"]).pack(anchor="w", pady=(0, 8))

room_tree = ttk.Treeview(lobby_card.inner, columns=("name", "members", "admins"),
                         show="headings", height=6, style="Odol.Treeview")
room_tree.column("members", anchor="center")
room_tree.column("admins", anchor="center")
room_tree.pack(fill="both", expand=True)
room_fit = theme.FitTable(room_tree, base_width=816)  # 816 = ความกว้างในการ์ดตอนหน้าต่างขนาดปกติ

# ========== เรียงห้อง — คลิกที่หัวคอลัมน์เพื่อเรียง กดซ้ำเพื่อสลับขึ้น/ลง ==========
# จำค่าที่เลือกไว้ เปิดโปรแกรมครั้งหน้าก็เรียงแบบเดิม
ROOM_HEADS = {"name": "🏷️ ชื่อห้อง", "members": "👥 พนักงาน", "admins": "🛡️ แอดมิน"}
room_sort = {"col": prefs.get("room_sort_col", "name"),
             "desc": prefs.get("room_sort_desc", False)}
if room_sort["col"] not in ROOM_HEADS:
    room_sort["col"] = "name"


def _natural_key(text):
    """เรียงชื่อที่มีเลขให้ถูกใจคน — "กะเช้า 2" ต้องมาก่อน "กะเช้า 10" ไม่ใช่เรียงตามตัวอักษรดิบ"""
    return [int(p) if p.isdigit() else p.lower()
            for p in re.split(r"(\d+)", str(text or ""))]


def _refresh_room_heads():
    for col, label in ROOM_HEADS.items():
        arrow = ""
        if col == room_sort["col"]:
            arrow = "  ▼" if room_sort["desc"] else "  ▲"
        room_tree.heading(col, text=label + arrow,
                          command=(lambda c=col: sort_rooms_by(c)))
    room_fit.refresh()  # หัวคอลัมน์ยาวขึ้น (มีลูกศร) — จัดความกว้างใหม่


def sort_rooms_by(col):
    if room_sort["col"] == col:
        room_sort["desc"] = not room_sort["desc"]  # คอลัมน์เดิม = สลับทิศ
    else:
        room_sort["col"], room_sort["desc"] = col, False
    prefs.set("room_sort_col", room_sort["col"])
    prefs.set("room_sort_desc", room_sort["desc"])
    _refresh_room_heads()
    render_rooms(state.get("rooms") or [])


def sorted_rooms(rooms):
    col = room_sort["col"]
    if col == "name":
        key = lambda r: _natural_key(r.get("name"))
    else:
        # เรียงตามจำนวนคน — จำนวนเท่ากันให้เรียงชื่อต่อ ลำดับจะได้ไม่สลับไปมาทุกครั้งที่รีเฟรช
        key = lambda r: (int(r.get(col) or 0), _natural_key(r.get("name")))
    return sorted(rooms, key=key, reverse=room_sort["desc"])


_refresh_room_heads()

lobby_btns = tk.Frame(lobby, bg=C["bg"])
lobby_btns.pack(pady=8)
GoldButton(lobby_btns, "🚪 เข้าห้องที่เลือก", w=200, kind="gold",
           command=lambda: enter_selected_room(), bg=C["bg"]).pack(side="left", padx=6)
GoldButton(lobby_btns, "🔄 รีเฟรช", w=130, kind="blue",
           command=lambda: refresh_now(), bg=C["bg"]).pack(side="left", padx=6)
GoldButton(lobby_btns, "📜 ประวัติการเช็ค", w=190, kind="dark",
           command=lambda: open_history(), bg=C["bg"]).pack(side="left", padx=6)
GoldButton(lobby_btns, "📊 สถิติกะนี้", w=170, kind="dark",
           command=lambda: open_day_stats(), bg=C["bg"]).pack(side="left", padx=6)
GoldButton(lobby_btns, "🗑️ ลบห้อง", w=140, kind="red",
           command=lambda: delete_selected_room(), bg=C["bg"]).pack(side="left", padx=6)

create_card = RoundedCard(lobby, 860, 108, fill=C["panel"])
create_card.pack(pady=6)
tk.Label(create_card.inner, text="➕ สร้างห้องใหม่:", font=F_BOLD,
         bg=C["panel"], fg=C["text"]).pack(side="left", padx=(4, 10))
new_room_entry = tk.Entry(create_card.inner, font=F_NORMAL, width=28, bg=C["field"],
                          fg=C["text"], insertbackground=C["gold"], relief="flat", bd=10)
new_room_entry.pack(side="left", padx=(0, 14))
GoldButton(create_card.inner, "✨ สร้างห้อง", w=170, kind="blue",
           command=lambda: create_room(), bg=C["panel"]).pack(side="left")

# ✅ แสดงโดเมนเซิร์ฟเวอร์คลาวด์ (Railway) — อ่านอย่างเดียว โดเมนถาวรไม่ต้องแก้
config_row = tk.Frame(lobby, bg=C["bg"])
config_row.pack(pady=(8, 4))
tk.Label(config_row, text="☁️ เซิร์ฟเวอร์คลาวด์:", font=F_SMALL, bg=C["bg"],
         fg=C["gold_light"]).pack(side="left", padx=(0, 8))
domain_entry = tk.Entry(config_row, font=F_SMALL, width=44, bg=C["field"],
                        fg=C["text"], insertbackground=C["gold"], relief="flat", bd=6)
domain_entry.pack(side="left", padx=(0, 8))
domain_entry.insert(0, SERVER_DOMAIN)
domain_entry.config(state="readonly")

net_row = tk.Frame(lobby, bg=C["bg"])
net_row.pack(pady=(4, 0))
tk.Label(net_row, text="🌐 เชื่อมต่อเองไม่ได้? ใส่ IP หรือลิงก์เซิร์ฟเวอร์:", font=F_SMALL,
         bg=C["bg"], fg=C["muted"]).pack(side="left", padx=(0, 8))
ip_entry = tk.Entry(net_row, font=F_SMALL, width=26, bg=C["field"], fg=C["text"],
                    insertbackground=C["gold"], relief="flat", bd=6)
ip_entry.pack(side="left", padx=(0, 8))
ip_entry.bind("<KeyRelease>", lambda e: state.update(manual_ip=ip_entry.get().strip()))
GoldButton(net_row, "🔌 เชื่อมต่อ", w=130, h=34, kind="gold", font=F_SMALL,
           command=lambda: manual_connect(), bg=C["bg"]).pack(side="left")
ip_entry.bind("<Return>", lambda e: manual_connect())
# แถวใต้ตารางห้องจองที่ก่อน (ไล่จากล่างขึ้นบน) — ตารางห้องยืด/หดเก็บที่เหลือ
for _w in (net_row, config_row, create_card, lobby_btns):
    _w.pack_configure(side="bottom", before=lobby_card)

# ========== หน้าในห้อง ==========
room_view = tk.Frame(body, bg=C["bg"])

room_head = tk.Frame(room_view, bg=C["bg"])
room_head.pack(fill="x", padx=32, pady=(16, 4))
room_name_label = tk.Label(room_head, text="", font=F_TITLE, bg=C["bg"], fg=C["gold"])
room_name_label.pack(side="left")
room_info_label = tk.Label(room_head, text="", font=F_NORMAL, bg=C["bg"], fg=C["muted"])
room_info_label.pack(side="left", padx=16, pady=(6, 0))

member_card = RoundedCard(room_view, 980, 360)
member_card.pack(fill="both", expand=True, padx=24, pady=6)  # ยืด-หดตามหน้าต่าง
member_tree = ttk.Treeview(member_card.inner,
                           columns=("name", "status", "time", "elapsed", "activity", "today"),
                           show="tree headings", height=7, selectmode="extended", style="Odol.Treeview")
# คอลัมน์ #0 ใช้โชว์จุดสีของการเช็คชื่อ 3 รอบ — Treeview ใส่รูปได้เฉพาะคอลัมน์นี้
member_tree.heading("#0", text="🔔 เช็คชื่อ")           # หัวคอลัมน์เปลี่ยนตามรอบปัจจุบันเอง
member_tree.heading("name", text="👤 ชื่อ")
member_tree.heading("status", text="📊 สถานะ")
member_tree.heading("time", text="🕐 เวลาเข้างาน")
member_tree.heading("elapsed", text="⏱️ ใช้เวลา")
member_tree.heading("activity", text="🏃 สถานะตอนนี้")
member_tree.heading("today", text="📊 ออกไปกะนี้")     # รวมเวลาออกไปข้างนอกในรอบกะนี้
# ความกว้างคอลัมน์ + ขนาดตัวหนังสือ คำนวณจากข้อความจริงและความกว้างหน้าต่าง (FitTable)
member_tree.column("#0", anchor="w")
member_tree.column("status", anchor="center")
member_tree.column("time", anchor="center")
member_tree.column("elapsed", anchor="center")
member_tree.column("activity", anchor="w")
member_tree.column("today", anchor="center")
member_tree.pack(fill="both", expand=True)
member_fit = theme.FitTable(member_tree, base_width=936)  # 936 = ความกว้างในการ์ดตอนหน้าต่างขนาดปกติ
member_tree.tag_configure("over", foreground=C["red"])  # ออกไปเกินเวลาที่กำหนด
member_tree.tag_configure("muted", foreground=C["muted"])
member_tree.tag_configure("amber", foreground=C["amber"])
member_tree.tag_configure("green", foreground=C["green"])

room_btns = tk.Frame(room_view, bg=C["bg"])
# ปุ่มกับคำแนะนำติดล่างเสมอ — หน้าต่างเตี้ยลง ตารางหดก่อน ปุ่มไม่หาย
room_btns.pack(side="bottom", pady=12, before=member_card)
GoldButton(room_btns, "🔔 เช็คชื่อคนที่เลือก", w=250, kind="gold",
           command=lambda: check_selected(), bg=C["bg"]).pack(side="left", padx=10)
GoldButton(room_btns, "✖ ยกเลิกเรียก", w=190, kind="red",
           command=lambda: cancel_selected(), bg=C["bg"]).pack(side="left", padx=10)
GoldButton(room_btns, "🚪 ออกจากห้อง", w=190, kind="dark",
           command=lambda: leave_room(), bg=C["bg"]).pack(side="left", padx=10)

member_manage_btns = tk.Frame(room_view, bg=C["bg"])
member_manage_btns.pack(side="bottom", pady=(4, 0), before=member_card)
GoldButton(member_manage_btns, "↪ ย้ายคนที่เลือกไปห้องอื่น", w=290, kind="blue",
           command=lambda: move_selected_members(), bg=C["bg"]).pack(side="left", padx=10)
GoldButton(member_manage_btns, "⛔ เตะคนที่เลือกออกจากห้อง", w=290, kind="red",
           command=lambda: kick_selected_members(), bg=C["bg"]).pack(side="left", padx=10)

def _timeout_text(seconds):
    seconds = int(seconds or 600)
    return f"{seconds // 60} นาที" if seconds % 60 == 0 else f"{seconds} วินาที"


def _room_hint_text(timeout=None):
    base = "💡 Ctrl / Shift + คลิก เพื่อเลือกหลายคน • ดับเบิลคลิกที่ชื่อเพื่อเรียกเช็คชื่อ"
    if not timeout:  # เซิร์ฟเวอร์รุ่นเก่า — ยังไม่มีกติกา 10 นาที/การยกเลิก อย่าบอกสิ่งที่ยังใช้ไม่ได้
        return base
    return (f"{base}  •  ไม่กดยืนยันภายใน {_timeout_text(timeout)} = ไม่ตอบ\n"
            "กดเรียกผิด (เช่น คนนั้นไปเข้าห้องน้ำ/กินข้าวอยู่) เลือกชื่อแล้วกด "
            "✖ ยกเลิกเรียก — ไม่นับว่าไม่ตอบ (ขึ้นไม่ตอบไปแล้วก็ยังยกเลิกได้)")


room_hint = tk.Label(room_view, text=_room_hint_text(), font=F_SMALL, bg=C["bg"],
                     fg=C["muted"], justify="center")
room_hint.pack(side="bottom", before=room_btns)


def refit():
    # ปรับขนาดหน้าต่างให้พอดีกับหน้าที่กำลังแสดง (เนื้อหาแต่ละหน้าสูงไม่เท่ากัน)
    theme.fit_window(root, min_w=900, min_h=640, pad_h=8)


def show_lobby():
    status_info["people"] = {}  # ออกจากห้องแล้วล้างข้อมูลสถานะของห้องเก่า
    state["members_cache"] = None
    room_view.pack_forget()
    lobby.pack(fill="both", expand=True)
    root.title(f"🔔 {APP_NAME} — แอดมิน")
    refit()


def show_room(room):
    lobby.pack_forget()
    room_view.pack(fill="both", expand=True)
    room_name_label.config(text=f"📌 ห้อง: {room}")
    root.title(f"🔔 {APP_NAME} — ห้อง {room}")
    refit()


# ========== การกระทำ ==========
def require_connection():
    if not state["connected"]:
        messagebox.showwarning("⚠️ ยังไม่เชื่อมต่อ", "ยังเชื่อมต่อเซิร์ฟเวอร์ไม่ได้\nกรุณาเปิดเซิร์ฟเวอร์แล้วเปิดโปรแกรมนี้ใหม่")
        return False
    return True


def _clear_member_rows(clear_pending=True):
    state["room_ready"] = False
    state["members_cache"] = None
    status_info["people"] = {}
    member_tree.delete(*member_tree.get_children())
    if clear_pending:
        state.pop("pending_room_state", None)
        state.pop("pending_member_status", None)


def _room_action_current(room, generation):
    data = state.get("members_cache") or {}
    return (state.get("connected") and state.get("room_ready")
            and state.get("connection_generation", 0) == generation
            and state.get("joined_generation") == generation
            and state.get("room") == room and state.get("join_target") == room
            and data.get("room") == room)


def require_room_ready():
    if _room_action_current(state.get("room"), state.get("connection_generation", 0)):
        return True
    messagebox.showwarning("⚠️ รอรายชื่อสมาชิก", "กำลังเข้าห้องหรือโหลดรายชื่อใหม่ กรุณารอสักครู่แล้วเลือกสมาชิกอีกครั้ง")
    return False


def create_room():
    if not require_connection():
        return
    name = new_room_entry.get().strip()
    if not name:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาใส่ชื่อห้อง")
        return
    state["join_target"] = name
    state["joined_generation"] = None
    _clear_member_rows()
    sio.emit("create_room", name)


def enter_selected_room():
    if not require_connection():
        return
    sel = room_tree.selection()
    if not sel:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเลือกห้องจากตารางก่อน")
        return
    room = room_tree.item(sel[0], "values")[0]
    state["join_target"] = room
    state["joined_generation"] = None
    _clear_member_rows()
    sio.emit("join_room_admin", room)


def enter_room_on_double_click(event):
    if room_tree.identify_region(event.x, event.y) not in ("cell", "tree"):
        return
    row = room_tree.identify_row(event.y)
    if not row:
        return
    room_tree.selection_set(row)
    room_tree.focus(row)
    enter_selected_room()
    return "break"


def delete_selected_room():
    if not require_connection():
        return
    sel = room_tree.selection()
    if not sel:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเลือกห้องที่จะลบก่อน")
        return
    room = room_tree.item(sel[0], "values")[0]
    if messagebox.askyesno("🗑️ ยืนยันการลบห้อง",
                           f"ลบห้อง '{room}' ถาวรหรือไม่?\nทุกคนที่อยู่ในห้องจะถูกพาออกทันที"):
        sio.emit("delete_room", room)


def leave_room():
    if not require_connection():
        return
    state["joined_generation"] = None
    _clear_member_rows()
    sio.emit("leave_room")


def require_admin_name(action):
    # ✅ ต้องใส่ชื่อแอดมินก่อน — ประวัติจะได้ระบุได้ว่าใครเป็นคนกด
    if state.get("admin_name"):
        return True
    messagebox.showwarning("⚠️ แจ้งเตือน",
                           f"กรุณาใส่ชื่อแอดมิน (ช่องมุมขวาบน) ก่อน{action}\n"
                           "ประวัติจะบันทึกว่าใครเป็นคนกด")
    admin_name_entry.focus_set()
    return False


def check_selected():
    if not require_connection():
        return
    if not require_admin_name("เรียกเช็คชื่อ"):
        return
    if not require_room_ready():
        return
    sel = member_tree.selection()
    if not sel:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเลือกพนักงานที่จะเช็คชื่อก่อน")
        return
    # แถว "📴 หลุด" ไม่มีเครื่องให้ส่งเสียงไปหา — ข้ามไป (กลับเข้าห้องเมื่อไหร่ป๊อปอัพขึ้นเอง)
    sel = [s for s in sel if not str(s).startswith("orphan:")]
    if not sel:
        messagebox.showwarning("⚠️ แจ้งเตือน", "คนที่เลือกหลุดการเชื่อมต่ออยู่ — เรียกไม่ได้\n"
                                             "กลับเข้าห้องเมื่อไหร่ ป๊อปอัพจะขึ้นเองและนับเวลาต่อ")
        return
    rows = {m["sid"]: m for m in state["members_cache"].get("members", [])}
    if any(sid not in rows for sid in sel):
        messagebox.showwarning("⚠️ รายชื่อเปลี่ยนแล้ว", "กรุณาเลือกพนักงานจากรายชื่อปัจจุบันอีกครั้ง")
        return
    # ✅ แอดมินไม่มีเสียง เฉพาะพนักงานเท่านั้นที่ได้ยินเสียงแจ้ง
    room, generation = state["room"], state.get("connection_generation", 0)
    set_status("⏳ กำลังส่งคำขอเช็คชื่อ รอผลจากเซิร์ฟเวอร์...", C["amber"])
    for sid in sel:
        _send_check(sid, room, generation)


def _send_check(sid, room, generation):
    if not _room_action_current(room, generation):
        return
    done = {"ack": False}

    def on_ack(*args):
        done["ack"] = True
        result = args[0] if args and isinstance(args[0], dict) else {}

        def apply():
            if not _room_action_current(room, generation):
                return
            if result.get("ok"):
                set_status("🔔 เซิร์ฟเวอร์รับคำขอแล้ว — รอพนักงานกดยืนยัน", C["amber"])
            elif result.get("ok") is False:
                messagebox.showwarning("⚠️ เรียกไม่สำเร็จ", result.get("msg") or "กรุณาตรวจรายชื่อแล้วเลือกใหม่")
                set_status("เรียกไม่สำเร็จ — ตรวจรายชื่อปัจจุบันก่อนลองใหม่", C["red"])
            else:
                set_status("ส่งคำขอแล้ว แต่เซิร์ฟเวอร์ยังไม่ยืนยันผล — ตรวจสถานะสมาชิกก่อนลองซ้ำ", C["amber"])
        root.after(0, apply)

    def on_timeout():
        if not done["ack"] and _room_action_current(room, generation):
            set_status("ยังไม่ได้รับผลการเรียก — ตรวจสถานะสมาชิกก่อนลองซ้ำ", C["red"])

    try:
        sio.emit("check_member", {"target_sid": sid, "checker_name": state.get("admin_name", ""),
                                  "room": room, "ack": True}, callback=on_ack)
        root.after(8000, on_timeout)
    except Exception:
        set_status("ส่งคำขอไม่สำเร็จ — รอเชื่อมต่อใหม่และตรวจรายชื่อ", C["red"])


def cancel_selected():
    """ยกเลิกการเรียกที่ยังรอยืนยัน — กดเรียกผิดคน / คนนั้นไปเข้าห้องน้ำหรือกินข้าวอยู่
    ไม่นับว่าไม่ตอบ และป๊อปอัพที่เครื่องพนักงานจะปิดเอง"""
    if not require_connection():
        return
    if not require_admin_name("ยกเลิกการเรียก"):
        return
    if not require_room_ready():
        return
    room, generation = state["room"], state.get("connection_generation", 0)
    if not state.get("call_timeout"):
        messagebox.showwarning("⚠️ แจ้งเตือน", "เซิร์ฟเวอร์ยังเป็นรุ่นเก่า — ยังยกเลิกการเรียกไม่ได้\n"
                                             "รอสักครู่ให้เซิร์ฟเวอร์อัพเดทก่อน")
        return
    sel = member_tree.selection()
    if not sel:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเลือกพนักงานที่จะยกเลิกการเรียกก่อน")
        return
    data = state.get("members_cache") or {}
    rows = {m["sid"]: m for m in (data.get("members") or []) + (data.get("offline") or [])}
    # ยกเลิกได้: กำลังรอยืนยัน / หลุดไประหว่างรอ / ขึ้นไม่ตอบไปแล้ว (การเรียกล่าสุด)
    targets = [rows[s] for s in sel if s in rows
               and (rows[s].get("status") in ("pending", "offline")
                    or (rows[s].get("status") == "no_response" and rows[s].get("call")))]
    if not targets:
        messagebox.showwarning("⚠️ แจ้งเตือน",
                               "คนที่เลือกไม่มีการเรียกให้ยกเลิก\n"
                               "ยกเลิกได้เฉพาะคนที่ขึ้นว่า 🔔 รอยืนยัน / 📴 หลุด / ⌛ ไม่ตอบ")
        return
    names = "\n".join(f"• {m['name']}" for m in targets)
    if not messagebox.askyesno("✖ ยกเลิกการเรียก",
                               f"ต้องการยกเลิกการเรียกเช็คชื่อของ\n{names}\nใช่หรือไม่?\n\n"
                               "(ครั้งนี้จะไม่ถูกบันทึกว่าไม่ตอบ และป๊อปอัพที่เครื่องพนักงานจะปิดเอง)"):
        return
    for m in targets:
        if not _room_action_current(room, generation):
            messagebox.showwarning("⚠️ รายชื่อเปลี่ยนแล้ว", "กรุณารอรายชื่อใหม่และเลือกการเรียกที่จะยกเลิกอีกครั้ง")
            return
        _send_cancel(m["sid"], m["name"], m.get("call"), room, generation)


def _send_cancel(sid, name, call=None, room=None, generation=None):
    # รอคำตอบจากเซิร์ฟเวอร์ — ถ้าเงียบ แปลว่าเน็ตสะดุด
    if not _room_action_current(room, generation):
        return
    done = {"ack": False}

    def on_ack(*args):
        done["ack"] = True
        res = args[0] if args and isinstance(args[0], dict) else {}

        def _apply():
            if not _room_action_current(room, generation):
                return
            if res.get("ok"):
                set_status(f"✖ ยกเลิกการเรียก {res.get('name') or name} แล้ว — ไม่นับว่าไม่ตอบ",
                           C["green"])
            else:
                messagebox.showwarning("⚠️ ยกเลิกไม่สำเร็จ", res.get("msg") or "ยกเลิกไม่สำเร็จ")
        root.after(0, _apply)

    def on_timeout():
        if not done["ack"] and _room_action_current(room, generation):
            set_status(f"⚠️ ยกเลิกการเรียก {name} ไม่สำเร็จ — ติดต่อเซิร์ฟเวอร์ไม่ได้ ลองใหม่อีกครั้ง",
                       C["red"])

    try:
        sio.emit("cancel_check", {"target_sid": sid, "checker_name": state.get("admin_name", ""),
                                  "call": call, "room": room},
                 callback=on_ack)
        root.after(8000, on_timeout)
    except Exception:
        messagebox.showwarning("⚠️ ส่งไม่สำเร็จ", "การเชื่อมต่อขัดข้อง กรุณาลองใหม่อีกครั้ง")


def _selected_manage_members(action):
    """จับรายชื่อที่เลือกจากห้องปัจจุบัน ก่อนเปิดหน้าต่างยืนยันหรือเลือกห้อง"""
    if not require_connection() or not require_admin_name(action):
        return None
    if not require_room_ready():
        return None
    if state.get("member_action_pending"):
        messagebox.showwarning("⚠️ รอสักครู่", "กำลังจัดการสมาชิก กรุณารอผลจากเซิร์ฟเวอร์ก่อน")
        return None
    room = state.get("room")
    data = state.get("members_cache") or {}
    if not room or data.get("room") != room:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเข้าห้องและรอรายชื่อสมาชิกก่อน")
        return None
    selected = member_tree.selection()
    if not selected:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาเลือกสมาชิกในตารางก่อน\n"
                               "กด Ctrl หรือ Shift ค้างไว้เพื่อเลือกหลายคน")
        return None
    rows = {m["sid"]: m for m in data.get("members") or []}
    if any(sid not in rows for sid in selected):
        messagebox.showwarning("⚠️ สมาชิกไม่พร้อม", "บางคนที่เลือกออฟไลน์หรือออกจากห้องไปแล้ว\n"
                               "กรุณาเลือกเฉพาะสมาชิกที่ยังออนไลน์ในห้อง")
        return None
    return room, [rows[sid] for sid in selected]


def _member_names_text(members):
    names = [f"• {m['name']}" for m in members[:10]]
    if len(members) > 10:
        names.append(f"และอีก {len(members) - 10} คน")
    return "\n".join(names)


def _send_member_action(event, room, members, destination=None):
    """รอ ack ในเธรดแยก ให้ตารางกับปุ่มยังตอบสนองระหว่างรอเซิร์ฟเวอร์"""
    if not require_connection() or not require_room_ready():
        return
    if state.get("room") != room:
        messagebox.showwarning("⚠️ ห้องเปลี่ยนแล้ว", "กรุณาเลือกสมาชิกจากห้องปัจจุบันใหม่อีกครั้ง")
        return
    if state.get("member_action_pending"):
        return
    payload = {"targets": [m["sid"] for m in members], "room": room,
               "by": state.get("admin_name", "")}
    if destination is not None:
        payload["destination"] = destination
    state["member_action_pending"] = True
    set_status("⏳ กำลังจัดการสมาชิก รอผลจากเซิร์ฟเวอร์...", C["amber"])

    def apply_result(result):
        state["member_action_pending"] = False
        if not result.get("ok"):
            msg = result.get("msg") or "จัดการสมาชิกไม่สำเร็จ กรุณารีเฟรชรายชื่อแล้วลองใหม่"
            set_status(msg, C["red"])
            messagebox.showwarning("⚠️ จัดการสมาชิกไม่สำเร็จ", msg)
            return
        count = result.get("count", len(members))
        msg = result.get("msg") or (
            f"ย้ายสมาชิก {count} คนไปห้อง {destination} แล้ว" if destination is not None
            else f"เตะสมาชิก {count} คนออกจากห้องแล้ว")
        skipped = result.get("skipped") or []
        set_status(msg, C["amber"] if skipped else C["green"])
        if skipped:
            messagebox.showwarning("⚠️ จัดการสมาชิกได้บางส่วน",
                                   f"{msg}\nมี {len(skipped)} คนที่ไม่สำเร็จ "
                                   "(อาจหลุดการเชื่อมต่อหรือย้ายห้องไปแล้ว)\n"
                                   "ตรวจรายชื่อปัจจุบันก่อนดำเนินการอีกครั้ง")

    def work():
        try:
            result = sio.call(event, payload, timeout=10)
            if not isinstance(result, dict):
                result = {"ok": False, "msg": "เซิร์ฟเวอร์ยังไม่รองรับการจัดการสมาชิก "
                          "กรุณาอัปเดตเซิร์ฟเวอร์ก่อน"}
        except socketio.exceptions.TimeoutError:
            result = {"ok": False, "msg": "ยังไม่ได้รับคำตอบจากเซิร์ฟเวอร์\n"
                      "ตรวจรายชื่อห้องก่อนลองซ้ำ เพราะคำสั่งอาจดำเนินการไปแล้ว"}
        except Exception:
            result = {"ok": False, "msg": "การเชื่อมต่อขัดข้อง\n"
                      "รอเชื่อมต่อใหม่และตรวจรายชื่อห้องก่อนลองซ้ำ"}
        root.after(0, apply_result, result)

    threading.Thread(target=work, daemon=True).start()


def kick_selected_members():
    selected = _selected_manage_members("เตะสมาชิกออกจากห้อง")
    if selected is None:
        return
    room, members = selected
    if messagebox.askyesno("⛔ ยืนยันเตะสมาชิกออกจากห้อง",
                          f"เตะสมาชิก {len(members)} คนออกจากห้อง {room} ใช่หรือไม่?\n\n"
                          f"{_member_names_text(members)}\n\n"
                          "สมาชิกจะกลับไปหน้าเลือกห้อง และการเรียกที่ยังรอยืนยันจะถูกยกเลิก"):
        _send_member_action("kick_members", room, members)


def move_selected_members():
    selected = _selected_manage_members("ย้ายสมาชิก")
    if selected is None:
        return
    room, members = selected
    destinations = [r["name"] for r in sorted_rooms(state.get("rooms") or [])
                    if r.get("name") and r["name"] != room]
    if not destinations:
        messagebox.showwarning("⚠️ ยังไม่มีห้องปลายทาง", "กรุณาสร้างห้องอื่นก่อนย้ายสมาชิก")
        return
    win = tk.Toplevel(root)
    win.title("↪ ย้ายสมาชิกไปห้องอื่น")
    win.configure(bg=C["bg"])
    win.transient(root)
    win.resizable(False, False)
    tk.Label(win, text=f"ย้ายสมาชิก {len(members)} คนจากห้อง {room}",
             font=F_HEAD, bg=C["bg"], fg=C["gold_light"], wraplength=480).pack(padx=24, pady=(20, 10))
    tk.Label(win, text=_member_names_text(members), font=F_NORMAL, justify="left",
             bg=C["bg"], fg=C["text"], wraplength=480).pack(padx=24, anchor="w")
    tk.Label(win, text="เลือกห้องปลายทาง", font=F_BOLD,
             bg=C["bg"], fg=C["text"]).pack(padx=24, pady=(16, 6), anchor="w")
    destination = tk.StringVar(value=destinations[0])
    choice = ttk.Combobox(win, textvariable=destination, values=destinations,
                          state="readonly", font=F_NORMAL, width=40)
    choice.pack(padx=24, fill="x")

    def submit():
        target = destination.get()
        if state.get("room") != room:
            win.destroy()
            messagebox.showwarning("⚠️ ห้องเปลี่ยนแล้ว", "กรุณาเลือกสมาชิกจากห้องปัจจุบันใหม่อีกครั้ง")
            return
        if target not in {r.get("name") for r in state.get("rooms") or []} or target == room:
            messagebox.showwarning("⚠️ ไม่พบห้องปลายทาง", "ห้องที่เลือกอาจถูกลบไปแล้ว กรุณาเลือกใหม่", parent=win)
            return
        if not messagebox.askyesno("↪ ยืนยันย้ายสมาชิก",
                                  f"ย้ายสมาชิก {len(members)} คนจาก {room} ไป {target} ใช่หรือไม่?\n\n"
                                  "การเรียกที่ยังรอยืนยันจะนับเวลาต่อจากเดิม", parent=win):
            return
        win.destroy()
        _send_member_action("move_members", room, members, target)

    buttons = tk.Frame(win, bg=C["bg"])
    buttons.pack(pady=20)
    ttk.Button(buttons, text="ย้ายสมาชิก", command=submit).pack(side="left", padx=8)
    ttk.Button(buttons, text="ยกเลิก", command=win.destroy).pack(side="left", padx=8)
    win.bind("<Escape>", lambda _e: win.destroy())
    win.grab_set()
    choice.focus_set()


def force_rescan():
    # หยุดการเชื่อมต่อเดิม แล้วเริ่มสแกนหาเซิร์ฟเวอร์ใหม่ทุกช่องทางทันที
    def _work():
        try:
            if sio.connected:
                try:
                    sio.disconnect()
                except Exception:
                    pass
            else:
                try:
                    sio.shutdown()
                except Exception:
                    pass
            connect_worker()
        except Exception:
            pass
    threading.Thread(target=_work, daemon=True).start()


def refresh_now():
    if sio.connected:
        try:
            sio.emit("list_rooms")
        except Exception:
            pass
        set_status("🔄 รีเฟรชรายการห้องแล้ว", C["green"])
    else:
        set_status("🔄 กำลังค้นหาเซิร์ฟเวอร์อีกครั้ง...", C["amber"])
        force_rescan()


def manual_connect():
    addr = ip_entry.get().strip()
    if not addr:
        messagebox.showwarning("⚠️ แจ้งเตือน", "กรุณาใส่ IP หรือลิงก์เซิร์ฟเวอร์ก่อน")
        return
    state["manual_ip"] = addr
    set_status(f"🔌 กำลังเชื่อมต่อไปที่ {addr} ...", C["amber"])
    force_rescan()


# ========== 📊 หน้าสถิติการออกไปข้างนอกของพนักงาน (รายกะ 08:00-20:00 / 20:00-08:00) ==========
def open_day_stats():
    if not require_connection():
        return
    sio.emit("get_all_stats")
    set_status("📊 กำลังโหลดสถิติกะนี้...", C["muted"])


def _fmt_span(sec):
    """เวลาแบบสั้นให้พอดีช่อง ไม่ล้น — 1 ชม. 19 น. / 35 น. / 5 น. 12 วิ / 45 วิ"""
    sec = int(sec or 0)
    if sec >= 3600:
        return f"{sec // 3600} ชม. {sec % 3600 // 60} น."
    if sec >= 600:
        return f"{sec // 60} น."
    if sec >= 60:
        return f"{sec // 60} น. {sec % 60} วิ"
    return f"{sec} วิ"


def _period_text(data):
    """ช่วงที่สถิตินับอยู่ — เซิร์ฟเวอร์ส่งป้ายกะมาให้ เช่น "กะเช้า 08:00-20:00 · 25 ก.ย." """
    label = data.get("shift_label")
    if label:
        when = data.get("day_short") or data.get("day") or ""
        return f"{label} · {when}" if when else label
    return f"รอบวันที่ {data.get('day') or ''}".strip()


def show_day_stats_window(payload):
    if not payload.get("ok"):
        set_status("")
        messagebox.showwarning("📊 สถิติกะนี้", payload.get("msg") or "ยังดูสถิติไม่ได้ตอนนี้")
        return

    people = payload.get("people") or []
    acts = payload.get("activities") or []
    limits = payload.get("limits") or {}

    win = tk.Toplevel(root)
    win.title("📊 สถิติกะนี้")
    win.geometry("1040x600")
    win.configure(bg=C["bg"])
    try:
        if _icon is not None:
            win.iconphoto(False, _icon)
    except Exception:
        pass

    tk.Label(win, text=f"📊 สถิติกะนี้ · {len(people)} คน",
             font=F_HEAD, bg=C["bg"], fg=C["gold_light"]).pack(pady=(14, 2))
    tk.Label(win, text=_period_text(payload),
             font=F_SMALL, bg=C["bg"], fg=C["muted"]).pack(pady=(0, 8))

    search_row = tk.Frame(win, bg=C["bg"])
    search_row.pack(pady=(0, 6))
    tk.Label(search_row, text="🔍 ค้นหาชื่อ:", font=F_SMALL, bg=C["bg"],
             fg=C["muted"]).pack(side="left", padx=(0, 8))
    search_entry = tk.Entry(search_row, font=F_SMALL, width=26, bg=C["field"], fg=C["text"],
                            insertbackground=C["gold"], relief="flat", bd=6)
    search_entry.pack(side="left")

    table_wrap = tk.Frame(win, bg=C["card_dark"])
    table_wrap.pack(fill="both", expand=True, padx=24)
    cols = ["name"] + [f"act{i}" for i in range(len(acts))] + ["total", "over"]
    tree = ttk.Treeview(table_wrap, columns=cols, show="headings", style="Odol.Treeview")
    tree.heading("name", text="👤 ชื่อ")
    tree.column("name", anchor="w")
    for i, act in enumerate(acts):
        limit = limits.get(act)
        head = f"{act} ({int(limit) // 60} น.)" if limit else act
        tree.heading(f"act{i}", text=head)
        tree.column(f"act{i}", anchor="center")
    tree.heading("total", text="⏱️ รวม")
    tree.column("total", anchor="center")
    tree.heading("over", text="⚠️ เกินเวลา")
    tree.column("over", anchor="center")
    tree.tag_configure("over", foreground=C["red"])
    tree.tag_configure("out", foreground=C["amber"])
    vs = ttk.Scrollbar(table_wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vs.set)
    vs.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)

    def row_values(p):
        cells = [p.get("username") or ""]
        for act in acts:
            st = (p.get("activities") or {}).get(act) or {}
            count = int(st.get("count") or 0)
            cells.append(f"{count} ครั้ง · {_fmt_span(st.get('seconds'))}" if count or st.get("seconds") else "—")
        cells.append(f"{int(p.get('total_count') or 0)} ครั้ง · {_fmt_span(p.get('total_seconds'))}")
        cells.append(f"{p['over_count']} ครั้ง · {_fmt_span(p.get('over_seconds'))}"
                     if p.get("over_count") else "—")
        return cells

    def fill(keyword=""):
        tree.delete(*tree.get_children())
        key = keyword.strip().lower()
        for p in people:
            name = (p.get("username") or "")
            if key and key not in name.lower():
                continue
            cur = p.get("current") or None
            tag = "over" if p.get("over_count") else ("out" if cur else "")
            label = row_values(p)
            if cur:  # ยังไม่กลับที่นั่ง — บอกไว้ข้างชื่อเลย จะได้เห็นทันทีว่าใครยังออกอยู่
                label[0] = f"{label[0]}  🚪 {cur.get('activity') or ''}"
            tree.insert("", "end", tags=(tag,) if tag else (), values=label)
        fit.refresh()

    fit = theme.FitTable(tree, base_width=975)  # 975 = ความกว้างตารางตอนเปิดหน้าต่างขนาดปกติ
    fill()
    search_entry.bind("<KeyRelease>", lambda e: fill(search_entry.get()))

    def export_csv():
        shift = payload.get("shift") or ""
        default = f"สถิติกะ{shift}_{payload.get('day') or time.strftime('%Y%m%d')}.csv"
        path = filedialog.asksaveasfilename(
            title="บันทึกสถิติกะนี้", defaultextension=".csv",
            initialfile=default, filetypes=[("ไฟล์ CSV", "*.csv")])
        if not path:
            return
        try:
            # utf-8-sig เพื่อให้ Excel ภาษาไทยเปิดแล้วไม่เป็นตัวยึกยือ
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                head = ["ชื่อ"]
                for act in acts:
                    head += [f"{act} (ครั้ง)", f"{act} (วินาที)"]
                head += ["รวมครั้ง", "รวมวินาที", "เกินเวลา (ครั้ง)", "เกินเวลา (วินาที)", "ตอนนี้"]
                w.writerow(head)
                for p in people:
                    line = [p.get("username") or ""]
                    for act in acts:
                        st = (p.get("activities") or {}).get(act) or {}
                        line += [int(st.get("count") or 0), int(st.get("seconds") or 0)]
                    cur = p.get("current") or None
                    line += [int(p.get("total_count") or 0), int(p.get("total_seconds") or 0),
                             int(p.get("over_count") or 0), int(p.get("over_seconds") or 0),
                             (cur or {}).get("activity") or "อยู่ที่นั่ง"]
                    w.writerow(line)
            messagebox.showinfo("✅ บันทึกสำเร็จ", f"บันทึกสถิติแล้วที่:\n{path}")
        except OSError as e:
            messagebox.showerror("❌ บันทึกไม่สำเร็จ", f"เกิดข้อผิดพลาด:\n{e}")

    btns = tk.Frame(win, bg=C["bg"])
    btns.pack(pady=12)
    GoldButton(btns, "💾 บันทึกเป็นไฟล์ .csv", w=230, kind="gold",
               command=export_csv, bg=C["bg"]).pack(side="left", padx=8)
    GoldButton(btns, "🔄 โหลดใหม่", w=150, kind="blue",
               command=lambda: (win.destroy(), open_day_stats()), bg=C["bg"]).pack(side="left", padx=8)
    set_status("")


@sio.on("all_stats")
def on_all_stats(data):
    root.after(0, show_day_stats_window, data if isinstance(data, dict) else {})


# ========== หน้าประวัติการเช็คชื่อ ==========
def open_history():
    if not require_connection():
        return
    # ไม่ส่งอะไรไปด้วย — เซิร์ฟเวอร์รุ่นเก่ารับ get_history แบบไม่มีข้อมูลเท่านั้น
    # (เซิร์ฟเวอร์รุ่นใหม่ดูเวอร์ชันจาก set_identity เองว่าจะส่งรายการ "ยกเลิก" มาให้ไหม)
    sio.emit("get_history")
    set_status("📜 กำลังโหลดประวัติ...", C["muted"])


# ผลของการเรียกแต่ละครั้งในประวัติ — (ข้อความในตาราง, สี)
RESULT_TH = {"checked": ("✅ เข้างานแล้ว", "green"), "no_response": ("⌛ ไม่ตอบ", "amber"),
             "cancelled": ("🚫 ยกเลิก", "muted")}


def _result_csv(r):
    result = r.get("result")
    if result == "checked":
        return "เข้างานแล้ว"
    if result == "cancelled":
        why = [f"โดย {r['cancelled_by']}"] if r.get("cancelled_by") else []
        if r.get("cancelled_at"):
            why.append(f"เวลา {r['cancelled_at']}")
        if r.get("note"):
            why.append(r["note"])
        return "ยกเลิก" + (f" ({', '.join(why)})" if why else "")
    return "ไม่ตอบ"


def show_history_window(payload):
    records = payload.get("records", [])
    days = payload.get("days", 2)
    win = tk.Toplevel(root)
    win.title(f"📜 ประวัติการเช็คชื่อ (ย้อนหลัง {days} วัน)")
    win.geometry("1100x600")
    win.configure(bg=C["bg"])
    try:
        if _icon is not None:
            win.iconphoto(False, _icon)
    except Exception:
        pass

    tk.Label(win, text=f"📜 ประวัติการเช็คชื่อ — ทั้งหมด {len(records)} รายการ (ย้อนหลัง {days} วัน)",
             font=F_HEAD, bg=C["bg"], fg=C["gold_light"]).pack(pady=(14, 8))

    table_wrap = tk.Frame(win, bg=C["card_dark"])
    table_wrap.pack(fill="both", expand=True, padx=24)
    cols = ("date", "room", "name", "checker", "called", "confirmed", "elapsed", "result")
    tree = ttk.Treeview(table_wrap, columns=cols, show="headings", style="Odol.Treeview")
    heads = {"date": "📅 วันที่", "room": "🏷️ ห้อง", "name": "👤 ชื่อ",
             "checker": "🛡️ ผู้เรียก", "called": "🔔 กดเรียก", "confirmed": "✅ ยืนยัน",
             "elapsed": "⏱️ ใช้เวลา", "result": "📊 ผล"}
    for c in cols:
        tree.heading(c, text=heads[c])
        tree.column(c, anchor="w" if c in ("room", "name") else "center")
    tree.tag_configure("green", foreground=C["green"])
    tree.tag_configure("amber", foreground=C["amber"])
    tree.tag_configure("muted", foreground=C["muted"])
    vs = ttk.Scrollbar(table_wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vs.set)
    vs.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)

    for r in records:
        label, tag = RESULT_TH.get(r.get("result"), (r.get("result", ""), "amber"))
        if r.get("result") == "cancelled":  # บอกว่าใครกดยกเลิก — อาจไม่ใช่คนเดียวกับผู้เรียก
            if r.get("cancelled_by"):
                label = f"🚫 ยกเลิกโดย {r['cancelled_by']}"
            elif r.get("note"):
                label = f"🚫 ยกเลิก ({r['note']})"
        tree.insert("", "end", tags=(tag,), values=(
            r.get("date", ""), r.get("room", ""), r.get("name", ""),
            r.get("checker", "") or "—",
            r.get("called", ""), r.get("confirmed", "") or "—",
            f"{r['elapsed']} วิ" if r.get("elapsed") else "—", label,
        ))
    theme.FitTable(tree, base_width=1035)  # 1035 = ความกว้างตารางตอนเปิดหน้าต่างขนาดปกติ

    btns = tk.Frame(win, bg=C["bg"])
    btns.pack(pady=12)
    GoldButton(btns, "💾 บันทึกเป็นไฟล์ .zip", w=230, kind="gold",
               command=lambda: export_history_zip(records), bg=C["bg"]).pack(side="left", padx=8)
    GoldButton(btns, "🔄 โหลดใหม่", w=150, kind="blue",
               command=lambda: (win.destroy(), open_history()), bg=C["bg"]).pack(side="left", padx=8)


def export_history_zip(records):
    import tempfile
    default = f"ประวัติเช็คชื่อ_{time.strftime('%Y%m%d_%H%M')}.zip"
    path = filedialog.asksaveasfilename(
        title="บันทึกประวัติการเช็คชื่อ", defaultextension=".zip",
        initialfile=default, filetypes=[("ไฟล์บีบอัด ZIP", "*.zip")])
    if not path:
        return
    tmp_csv = None
    try:
        csv_name = "ประวัติเช็คชื่อ.csv"
        # ✅ บั๊ก #2 แก้: สร้างไฟล์ชั่วคราวในโฟลเดอร์ชั่วคราวระบบ (ชื่อไม่ซ้ำ) เสร็จแล้วลบเสมอ
        fd, tmp_csv = tempfile.mkstemp(suffix=".csv", text=True)
        os.close(fd)  # ปิด file descriptor ก่อนเขียน
        with open(tmp_csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["วันที่", "ห้อง", "ชื่อ", "ผู้เรียก", "เวลากดเรียก", "เวลายืนยัน", "ใช้เวลา(วินาที)", "ผล"])
            for r in records:
                w.writerow([r.get("date", ""), r.get("room", ""), r.get("name", ""),
                            r.get("checker", ""), r.get("called", ""), r.get("confirmed", ""),
                            r.get("elapsed", ""), _result_csv(r)])
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp_csv, csv_name)
        messagebox.showinfo("✅ บันทึกสำเร็จ", f"บันทึกประวัติแล้วที่:\n{path}")
    except Exception as e:
        messagebox.showerror("❌ บันทึกไม่สำเร็จ", f"เกิดข้อผิดพลาด:\n{e}")
    finally:
        # ✅ ลบไฟล์ชั่วคราวเสมอ แม้การเขียนหรือ zip ล้มเหลว
        if tmp_csv and os.path.exists(tmp_csv):
            try:
                os.remove(tmp_csv)
            except:
                pass


room_tree.bind("<Double-1>", enter_room_on_double_click)
member_tree.bind("<Double-1>", lambda e: check_selected())
new_room_entry.bind("<Return>", lambda e: create_room())


# ========== แสดงผลข้อมูลจากเซิร์ฟเวอร์ (เรียกใน main thread เท่านั้น) ==========
def render_rooms(rooms):
    state["rooms"] = rooms
    selected = room_tree.selection()
    keep = room_tree.item(selected[0], "values")[0] if selected else None
    room_tree.delete(*room_tree.get_children())
    for r in sorted_rooms(rooms):
        iid = room_tree.insert("", "end", values=(r["name"], r["members"], r["admins"]))
        if r["name"] == keep:
            room_tree.selection_set(iid)
    room_fit.refresh()


# ========== 🔗 ข้อมูลจากระบบ check-status (เซิร์ฟเวอร์ส่งมาให้สดๆ) ==========
# สีของจุดเช็คชื่อแต่ละรอบ — ใช้ชุดสีเดียวกับหน้าเว็บของระบบสถานะ
ROUND_COLOR = {"green": "#4ADE80",   # เช็คแล้ว
               "red": "#F87171",     # ประกาศรอบแล้วแต่ยังไม่เช็ค
               "gray": "#4A4463",    # ยังไม่ประกาศรอบนี้
               # ประกาศแล้วแต่ไม่รู้ว่าเช็คหรือยัง — กะดึกหลังเที่ยงคืนที่ check-status ส่งมาเป็นวันหยุดผิดๆ
               # (เซิร์ฟเวอร์เปลี่ยนให้เป็นรอบ 1 แดง + รอบที่เหลือ unknown)
               "unknown": "#8A84A3",
               "offshift": "#3A3550",
               "holiday": "#FBBF24",
               "dayoff": "#FBBF24"}
ACTIVITY_ICON = {"กลับที่นั่ง": "✅ อยู่ที่นั่ง", "ปวดหนัก": "🚻 ปวดหนัก",
                 "ปวดน้อย": "🚻 ปวดน้อย", "กินข้าว": "🍚 กินข้าว"}
_dot_images = {}  # เก็บรูปที่วาดแล้วไว้ใช้ซ้ำ (และกัน Tkinter ลบรูปทิ้งเพราะไม่มีใครอ้างอิง)


def _dots_image(rounds):
    """วาดจุดสี 3 วงเป็นรูปเล็กๆ — พื้นหลังโปร่งใส เลยใช้ได้ทั้งธีมมืดและสว่าง"""
    key = tuple(rounds)
    img = _dot_images.get(key)
    if img is not None:
        return img
    d, gap, pad = 13, 7, 3                       # ขนาดจุด, ระยะห่าง, ขอบ
    w = pad * 2 + d * 3 + gap * 2
    h = d + pad * 2
    img = tk.PhotoImage(width=w, height=h)       # รูปใหม่ = โปร่งใสทั้งหมด
    r = d / 2.0
    for i, st in enumerate(list(rounds)[:3]):
        color = ROUND_COLOR.get(st, ROUND_COLOR["gray"])
        cx = pad + i * (d + gap) + r
        cy = pad + r
        for y in range(h):                        # ไล่ทีละแถวให้ออกมาเป็นวงกลม
            dy = y + 0.5 - cy
            if abs(dy) > r:
                continue
            dx = math.sqrt(max(0.0, r * r - dy * dy))
            x0, x1 = int(round(cx - dx)), int(round(cx + dx))
            if x1 > x0:
                img.put(color, to=(x0, y, x1, y + 1))
    _dot_images[key] = img
    return img

status_info = {"people": {}, "round": 1}  # ข้อมูลล่าสุดของห้องที่กำลังดูอยู่


def _fmt_dur(seconds):
    seconds = int(seconds or 0)
    if seconds >= 3600:
        return f"{seconds // 3600} ชม. {seconds % 3600 // 60} น."
    return f"{seconds // 60} นาที" if seconds >= 60 else f"{seconds} วิ"


def _attendance_round(info):
    """Use the person's announced round; older servers keep the room fallback."""
    if "attendance_current_round" in info:
        current = info["attendance_current_round"]
        return current if type(current) is int and 0 <= current <= 3 else 0
    current = status_info.get("round")
    return current if type(current) is int and 1 <= current <= 3 else 1


def _attendance_heading():
    if any(isinstance(info, dict) and "attendance_current_round" in info
           for info in status_info["people"].values()):
        return "🔔 เช็คชื่อ (รอบของแต่ละคน)"
    return f"🔔 เช็คชื่อ (รอบ {status_info['round']})"


def _rounds_cell(info):
    """คืน (รูปจุดสี, ข้อความต่อท้าย) ของช่องเช็คชื่อ — เวลาโชว์เฉพาะรอบปัจจุบัน"""
    rounds = info.get("rounds") or []
    if not rounds:
        return None, "—"
    # ไม่ใช่กะนี้ / วันหยุด → เป็นข้อความไปเลย ไม่ต้องมีจุด (เหมือนหน้าเว็บของเขา)
    if rounds[0] in ("offshift", "holiday", "dayoff"):
        return None, {"offshift": "ไม่ใช่กะนี้", "holiday": "วันหยุด",
                      "dayoff": "วันหยุด (ลา)"}[rounds[0]]
    cur = _attendance_round(info)
    times = info.get("times") or []
    at = times[cur - 1] if cur and len(times) >= cur else ""
    return _dots_image(rounds), ("  " + at if at else "")


def _activity_text(info):
    act = info.get("activity") or ""
    label = ACTIVITY_ICON.get(act, act or "—")
    if act and act != "กลับที่นั่ง":
        label += f" · {_fmt_dur(info.get('duration'))}"
        if info.get("over"):
            label += " ⚠️"
    return label


def _today_text(info):
    """เวลาที่คนนี้ออกไปข้างนอกรวมในรอบกะนี้ (08:00-20:00 / 20:00-08:00)"""
    secs = int(info.get("total_today") or 0)
    return _fmt_dur(secs) if secs else "—"


def _status_cells(name):
    """คืน (รูปจุดสี, ข้อความช่องเช็คชื่อ, ข้อความสถานะ, เกินเวลาไหม, เวลารวมกะนี้) ของพนักงานคนหนึ่ง"""
    info = status_info["people"].get(name)
    if not info:
        return None, "—", "—", False, "—"
    if info.get("match") == "ambiguous":
        return None, "—", "❓ ชื่อซ้ำหลายคน", False, "—"
    if info.get("match") != "ok":
        return None, "—", "❓ ไม่พบในระบบ", False, "—"
    img, txt = _rounds_cell(info)
    return img, txt, _activity_text(info), bool(info.get("over")), _today_text(info)


@sio.on("do_update")
def on_do_update(data=None):
    # เซิร์ฟเวอร์สั่งให้อัพเดทเดี๋ยวนี้
    root.after(0, updater.force_update, root, "golden-bell-admin.exe", set_status)


@sio.on("members_status")
def on_members_status(data):
    generation = state.get("connection_generation", 0)
    root.after(0, _apply_member_status, data, generation)


def _apply_member_status(data, generation):
    if (generation != state.get("connection_generation", 0) or not state.get("connected")
            or data.get("room") != state.get("join_target")):
        return
    if not _room_action_current(data.get("room"), generation):
        state["pending_member_status"] = data
        return
    status_info["people"] = data.get("people") or {}
    status_info["round"] = data.get("current_round") or 1
    member_tree.heading("#0", text=_attendance_heading())
    render_members(state["members_cache"])


def render_members(data):
    if data["room"] != state["room"]:
        return
    room_info_label.config(text=f"👥 พนักงาน {len(data['members'])} คน  •  🛡️ แอดมิน {data['admins']} คน")
    state["members_cache"] = data  # เก็บไว้วาดใหม่ตอนข้อมูลสถานะอัปเดต
    selected = set(member_tree.selection())
    member_tree.delete(*member_tree.get_children())
    for m in data["members"] + (data.get("offline") or []):
        if m.get("offline"):
            label, tag = _pending_label(m), "muted"
            elapsed = "—"
        else:
            label, tag = STATUS_TH.get(m["status"], (m["status"], "muted"))
            if m["status"] == "pending" and m.get("deadline"):
                label = _pending_label(m)
            elapsed = f"{m['elapsed']} วิ" if m.get("elapsed") else "—"
        dots_img, rounds_txt, act_txt, over, today_txt = _status_cells(m["name"])
        member_tree.insert("", "end", iid=m["sid"],
                           text=rounds_txt, image=dots_img or "",
                           values=(m["name"], label, m.get("time") or "—", elapsed, act_txt, today_txt),
                           tags=("over",) if over else (tag,))
        if m["sid"] in selected:
            member_tree.selection_add(m["sid"])
    member_fit.refresh()


# ========== เหตุการณ์จากเซิร์ฟเวอร์ ==========
@sio.on("rooms_updated")
def on_rooms(data):
    generation = state.get("connection_generation", 0)
    def apply():
        if generation == state.get("connection_generation", 0) and state.get("connected"):
            render_rooms(data)
    root.after(0, apply)


def _pending_label(m):
    # นับถอยหลังเวลาที่เหลือก่อนจะนับว่าไม่ตอบ — ครบแล้วเซิร์ฟเวอร์เปลี่ยนเป็น "ไม่ตอบ" เอง
    left = max(0, math.ceil(m["deadline"] - time.monotonic()))
    if m.get("offline"):  # หลุดไประหว่างถูกเรียก — ยังนับเวลาอยู่ กลับเข้าห้องทันก็ยืนยันได้
        return f"📴 หลุด {left // 60}:{left % 60:02d}"
    return f"🔔 รอยืนยัน {left // 60}:{left % 60:02d}"


def _tick_countdown():
    # อัปเดตเฉพาะช่องสถานะของคนที่รอยืนยัน ทุกวินาที — ไม่วาดตารางใหม่ทั้งหมด (แถวที่เลือกไว้ไม่หลุด)
    try:
        if state["room"]:
            data = state.get("members_cache") or {}
            for m in (data.get("members") or []) + (data.get("offline") or []):
                if (m.get("status") == "pending" or m.get("offline")) and m.get("deadline") \
                        and member_tree.exists(m["sid"]):
                    member_tree.set(m["sid"], "status", _pending_label(m))
    finally:
        root.after(1000, _tick_countdown)


@sio.on("room_state")
def on_room_state(data):
    # เซิร์ฟเวอร์บอก "เหลือกี่วินาที" มา — แปลงเป็นเวลาสิ้นสุดบนนาฬิกาเครื่องนี้ทันทีที่ได้รับ
    # (ข้อมูลชุดนี้ถูกเก็บไว้วาดซ้ำตอนสถานะอัปเดต ถ้าเก็บเป็นวินาทีที่เหลือ ตัวนับจะเด้งกลับ)
    generation = state.get("connection_generation", 0)
    now = time.monotonic()
    for m in data.get("members") or []:
        if m.get("missed"):  # เซิร์ฟเวอร์ส่ง "wait" ไว้ให้โปรแกรมรุ่นเก่า — รุ่นนี้แสดงว่าไม่ตอบ
            m["status"] = "no_response"
        if m.get("left") is not None:
            m["deadline"] = now + m["left"]
    for m in data.get("offline") or []:
        m.update(offline=True, status="offline", deadline=now + (m.get("left") or 0))

    root.after(0, _apply_room_state, data, generation)


def _apply_room_state(data, generation):
    if (generation != state.get("connection_generation", 0) or not state.get("connected")
            or data.get("room") != state.get("join_target")):
        return
    revision = data.get("revision")
    if revision is not None:
        if type(revision) is not int or revision < 1:
            return
        revisions = state.setdefault("room_revisions", {})
        room = data["room"]
        if revision < revisions.get(room, 0):
            return
        revisions.pop(room, None)
        revisions[room] = revision
        if len(revisions) > 128:
            revisions.pop(next(iter(revisions)))
    if state.get("joined_generation") != generation or data.get("room") != state.get("room"):
        # Socket.IO dispatches packets on separate threads; keep the early snapshot
        # until its matching join is applied, without enabling actions prematurely.
        state["pending_room_state"] = data
        return
    state["call_timeout"] = data.get("call_timeout")
    room_hint.config(text=_room_hint_text(state["call_timeout"]))
    state["room_ready"] = True
    render_members(data)
    pending = state.pop("pending_member_status", None)
    if pending is not None:
        _apply_member_status(pending, generation)


@sio.on("joined_room")
def on_joined(data):
    generation = state.get("connection_generation", 0)
    def _apply():
        if (generation != state.get("connection_generation", 0) or not state.get("connected")
                or (state.get("join_target") is not None and data.get("room") != state["join_target"])):
            return
        if _room_action_current(data.get("room"), generation):
            return  # A duplicate join acknowledgment must not erase its fresh roster.
        _clear_member_rows(clear_pending=False)
        state["room"] = data["room"]
        state["join_target"] = data["room"]
        state["joined_generation"] = generation
        show_room(data["room"])
        set_status(f"✅ เข้าห้อง {data['room']} แล้ว")
        pending = state.pop("pending_room_state", None)
        if pending is not None:
            _apply_room_state(pending, generation)
    root.after(0, _apply)


@sio.on("left_room")
def on_left(_):
    generation = state.get("connection_generation", 0)
    def _apply():
        if generation != state.get("connection_generation", 0):
            return
        _clear_member_rows()
        state["joined_generation"] = None
        state["join_target"] = None
        state["room"] = None
        show_lobby()
        set_status("ออกจากห้องแล้ว")
    root.after(0, _apply)


@sio.on("error_msg")
def on_error(data):
    root.after(0, lambda: messagebox.showwarning("⚠️ แจ้งเตือน", data.get("msg", "เกิดข้อผิดพลาด")))


@sio.on("history_data")
def on_history(data):
    root.after(0, show_history_window, data)


@sio.event
def disconnect():
    if shutdown_event.is_set():
        return
    state["connection_generation"] = state.get("connection_generation", 0) + 1
    generation = state["connection_generation"]
    state["room_revisions"] = {}
    state["connected"] = False
    state["room_ready"] = False
    state["joined_generation"] = None
    state["members_cache"] = None
    def _apply():
        if shutdown_event.is_set() or generation != state.get("connection_generation", 0):
            return
        _clear_member_rows()
        shown = state["last_url"] or "เซิร์ฟเวอร์"
        addr_label.config(text=f"📍 {shown}  •  ⚠️ หลุดการเชื่อมต่อ กำลังต่อใหม่...")
    root.after(0, _apply)
    # ✅ ถ้าไลบรารีต่อ URL เดิมไม่ติดใน 12 วิ → สแกนหาทุกช่องทางใหม่ (LAN/ลิงก์/ช่องกรอก)
    if not state.get("watchdog"):
        state["watchdog"] = True
        threading.Thread(target=reconnect_watchdog, daemon=True).start()


@sio.event
def connect_error(data):
    if shutdown_event.is_set():
        return
    # เซิร์ฟเวอร์ปฏิเสธพร้อมเหตุผล (เช่น รหัสเข้าระบบไม่ตรง) — ต้องบอกความจริง ไม่ใช่ "หาไม่เจอ"
    msg = data.get("message") if isinstance(data, dict) else (data if isinstance(data, str) else "")
    if msg:
        root.after(0, set_status, f"⛔ เซิร์ฟเวอร์ปฏิเสธ: {msg}", C["red"])


@sio.event
def connect():
    if shutdown_event.is_set():
        return
    state["connection_generation"] = state.get("connection_generation", 0) + 1
    generation = state["connection_generation"]
    state["room_revisions"] = {}
    state["room_ready"] = False
    state["joined_generation"] = None
    state["join_target"] = state.get("room")
    state["members_cache"] = None
    def _apply():
        if shutdown_event.is_set() or generation != state.get("connection_generation", 0):
            return
        _clear_member_rows()
        state["connected"] = True
        shown = state["last_url"] or f"{MY_IP}:{PORT}"
        addr_label.config(text=f"📍 เซิร์ฟเวอร์: {shown}  •  ✅ เชื่อมต่อแล้ว")
        set_status("✅ เชื่อมต่อเซิร์ฟเวอร์แล้ว")
        if state["room"] is None:
            show_lobby()
    root.after(0, _apply)
    # ✅ บอกเซิร์ฟเวอร์ว่านี่คือโปรแกรมแอดมิน — จะได้กดดูสถิติได้ตั้งแต่หน้าล็อบบี้ (ยังไม่ได้เข้าห้อง)
    #    และเซิร์ฟเวอร์นับเวอร์ชันของเครื่องแอดมินได้ด้วย
    try:
        sio.emit("set_identity", {"app": "admin", "version": updater.APP_VERSION})
    except Exception:
        pass
    # ✅ เน็ตสะดุดแล้วต่อกลับมา — เข้าห้องเดิมคืนอัตโนมัติ (เซิร์ฟเวอร์ล้างสถานะตอนหลุด)
    if state["room"]:
        try:
            sio.emit("join_room_admin", state["room"])
        except Exception:
            pass


# ========== เชื่อมต่อ — ทำงานเบื้องหลัง ลองใหม่เรื่อย ๆ จนกว่าจะเจอ ==========
def candidate_urls():
    urls = []
    # 🧪 ทดสอบกับเซิร์ฟเวอร์ตัวอื่น: ตั้ง env ODOL_URL แล้วเปิดโปรแกรม (ใช้ชื่อเดียวกับใน tests/)
    test_url = os.environ.get("ODOL_URL", "").strip()
    if test_url:
        urls.append(normalize_target(test_url))
    if state["manual_ip"]:
        urls.append(normalize_target(state["manual_ip"]))  # ที่ผู้ใช้พิมพ์เอง มาก่อน
    if PINNED:
        urls.append(normalize_target(PINNED))  # ที่อยู่ปักไว้ในไฟล์ตั้งค่า (ชุด .zip)
    urls.append(f"https://{SERVER_DOMAIN}")  # ☁️ เซิร์ฟเวอร์คลาวด์ Railway — ช่องทางหลัก
    for ip in discover_servers():
        urls.append(f"http://{ip}:{PORT}")
    urls.append(f"http://127.0.0.1:{PORT}")
    urls.extend(SERVER_URLS_TO_TRY)
    return [u for u in dict.fromkeys(urls) if u]


def connect_worker():
    if shutdown_event.is_set():
        return
    if state.get("worker_running"):
        return  # มีตัวสแกนทำงานอยู่แล้ว
    state["worker_running"] = True
    try:
        while not shutdown_event.is_set() and not sio.connected:
            for url in candidate_urls():
                if shutdown_event.is_set() or sio.connected:
                    return
                try:
                    root.after(0, set_status, f"🔍 กำลังเชื่อมต่อ: {url}")
                    state["last_url"] = url
                    sio.connect(url, auth={"code": ACCESS_CODE}, wait_timeout=10)
                    if shutdown_event.is_set():
                        sio.disconnect()  # Exit may have begun while connect was in flight.
                    return
                except Exception:
                    continue
            if shutdown_event.is_set():
                return
            root.after(0, set_status,
                       "❌ ยังไม่พบเซิร์ฟเวอร์ — เปิดโปรแกรมเซิร์ฟเวอร์ก่อน หรือใส่ IP/ลิงก์ในช่องด้านล่าง (กำลังลองใหม่อัตโนมัติ...)",
                       C["red"])
            if shutdown_event.wait(3):
                return
    except Exception:
        pass  # หน้าต่างถูกปิดระหว่างรอ — จบ thread เงียบ ๆ
    finally:
        state["worker_running"] = False


def reconnect_watchdog():
    # เปิดโอกาสให้ไลบรารีต่อ URL เดิมก่อน — ถ้าไม่สำเร็จ หยุดมันแล้วกลับไปสแกนทุกช่องทาง
    try:
        if shutdown_event.wait(12):
            return
        if not shutdown_event.is_set() and not sio.connected:
            try:
                sio.shutdown()
            except Exception:
                pass
            connect_worker()
    except Exception:
        pass
    finally:
        state["watchdog"] = False


tray_icon = tray.Tray(resource_path("logo.ico"), f"🔔 {APP_NAME} — แอดมิน")
_apply_and_restart = updater.apply_and_restart


def apply_admin_update(new_path):
    # A swap queued before Exit must not reopen the app during network cleanup.
    if not shutdown_event.is_set():
        return _apply_and_restart(new_path)


def show_window():
    if shutdown_event.is_set():
        return
    state["hidden"] = False
    root.deiconify()
    root.lift()
    try:
        root.focus_force()
    except Exception:
        pass


def hide_window():
    """Close hides the admin UI while its room and network connection stay alive."""
    if shutdown_event.is_set():
        return
    state["hidden"] = bool(tray_icon.running)
    if not tray_icon.running:
        root.iconify()  # Keep a taskbar entry when the tray cannot be created.
        return
    root.withdraw()
    if not state.get("tray_hint"):
        state["tray_hint"] = True
        tray_icon.notify("แอดมินยังทำงานอยู่ — คลิกไอคอนกระดิ่งเพื่อเปิด หรือคลิกขวาเพื่อออก",
                         f"{APP_NAME} — แอดมิน")


def _disconnect_and_close():
    # Keep Tk responsive while Socket.IO waits for its background threads.
    try:
        sio.shutdown()
    except Exception:
        try:
            sio.disconnect()
        except Exception:
            pass
    finally:
        try:
            root.after(0, root.destroy)
        except Exception:
            pass


def quit_app():
    if shutdown_event.is_set():
        return
    shutdown_event.set()
    sio.reconnection = False
    state["connected"] = False
    tray_icon.stop()
    threading.Thread(target=_disconnect_and_close, daemon=True).start()


def setup_tray():
    updater.apply_and_restart = apply_admin_update
    root.protocol("WM_DELETE_WINDOW", hide_window)
    tray_icon.start([
        ("เปิดหน้าต่างแอดมิน", lambda: root.after(0, show_window), {"default": True}),
        None,
        ("ออกจากโปรแกรมแอดมิน", lambda: root.after(0, quit_app)),
    ])
    updater.before_restart.append(tray_icon.hide_now)
    updater.restart_failed.append(tray_icon.show_again)
    updater.restart_args = lambda: ["--tray"] if state.get("hidden") else []
    if START_HIDDEN:
        hide_window()


setup_tray()
init_sound()
show_lobby()
_tick_countdown()
threading.Thread(target=connect_worker, daemon=True).start()
root.after(60, refit)  # จัดขนาดหน้าต่างให้พอดีเนื้อหาหลัง widget วางตัวเสร็จ
# 🔄 อัพเดทอัตโนมัติ — เช็คเงียบๆ ตอนเปิด ถ้ามีเวอร์ชันใหม่ก็โหลดและเปิดใหม่ให้เอง
updater.auto_update(root, "golden-bell-admin.exe", set_status)
# เครื่องที่เปิดค้างทั้งวัน — คอยดูเป็นระยะ เจอแล้วบอกให้รู้ (ไม่รีสตาร์ทกลางคัน)
# อัพเดทเองระหว่างเปิดค้างได้ ถ้าไม่มีใครค้างสถานะ "รอยืนยัน" อยู่
updater.watch_for_updates(root, "golden-bell-admin.exe", set_status,
                          can_update=lambda: not any(
                              m.get("status") == "pending"
                              for m in ((state.get("members_cache") or {}).get("members") or [])))
root.mainloop()

shutdown_event.set()
sio.reconnection = False
tray_icon.stop()
try:
    sio.shutdown()
except:
    pass
