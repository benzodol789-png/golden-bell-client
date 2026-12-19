# 🔔 กระดิ่งทอง มรณะ — โปรแกรมฝั่งผู้ใช้ (Client)

โปรแกรม Windows สำหรับระบบเช็คชื่อ "กระดิ่งทอง มรณะ" — เชื่อมต่อเซิร์ฟเวอร์คลาวด์ `https://goldenbell.jed89.com`

- `admin.py` — โปรแกรมแอดมิน: สร้างห้อง เรียกเช็คชื่อ ดูประวัติ สถิติ และตั้งกลุ่ม Telegram รายบุคคล
- `student.py` — โปรแกรมพนักงาน: เข้าห้อง รอเรียก กดยืนยันเช็คชื่อ สถิติของตัวเอง ป้ายเตือน
- `updater.py` — อัปเดตตัวเองจาก GitHub Releases (ตรวจตอนเปิดและทุก 30 นาที)

## ดาวน์โหลดรุ่นล่าสุด

- [ชุดแอดมิน + พนักงาน (ZIP)](https://github.com/benzodol789-png/golden-bell-client/releases/latest/download/golden-bell.zip) — แตกไฟล์ก่อนใช้งาน
- [โปรแกรมพนักงานอย่างเดียว (EXE)](https://github.com/benzodol789-png/golden-bell-client/releases/latest/download/golden-bell-employee.exe)

ลิงก์เดิมใช้ได้กับรุ่นใหม่ทุกครั้ง

## เอกสาร

| | |
|---|---|
| [docs/ขั้นตอน/](docs/ขั้นตอน/README.md) | วิธีทำทุกขั้น แยกไฟล์ละขั้น — ทดสอบ, build, ปล่อยรุ่น, อัปเดตเงียบ, deploy, ย้อนรุ่น |
| [docs/ฟีเจอร์/](docs/ฟีเจอร์/README.md) | ฟังก์ชันของแต่ละรุ่น |
| [docs/โครงสร้างโค้ด.md](docs/โครงสร้างโค้ด.md) | แต่ละไฟล์ทำอะไร |

## คำสั่งที่ใช้บ่อย

```
py -3 -B -X utf8 -m unittest discover -s tests                 # ทดสอบ
py -3 -m PyInstaller เช็คชื่อ-ครู.spec --noconfirm               # build แอดมิน
py -3 -m PyInstaller เช็คชื่อ-นักเรียน.spec --noconfirm           # build พนักงาน
py -3 release.py "สรุปสิ่งที่ใหม่"                                # ปล่อยรุ่น (อ่าน docs/ขั้นตอน/04 ก่อน)
```
