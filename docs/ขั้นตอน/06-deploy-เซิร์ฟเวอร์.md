# 06 — Deploy เซิร์ฟเวอร์

**ใช้เมื่อ:** แก้ฝั่งเซิร์ฟเวอร์กระดิ่งทอง (goldenbell.jed89.com) หรือระบบกลาง Telegram (broker)
**ต้องมีก่อน:** โค้ดเซิร์ฟเวอร์อยู่ใน repo `golden-bell-independent` (ไม่ใช่ repo นี้) · ทดสอบผ่าน · เจ้าของระบบสั่ง

## ทำ
1. ทดสอบในเครื่องตามคำสั่งใน `golden-bell-independent/AGENTS.md` (หัวข้อ Commands)
2. commit ให้ worktree สะอาด
3. **สำรองข้อมูลก่อนทุกครั้ง** แล้วทดลองกู้คืนไฟล์สำรอง
   - กระดิ่งทอง: `tools/backup_bell_files.py`
   - broker: `private_broker_backup.py` (สำเนาฐานข้อมูลแบบอ่านอย่างเดียว)
4. ตั้งตัวแปร `BROKER_RELEASE` / เลข commit (ถ้ามี) ด้วย `--skip-deploys` แล้ว deploy จากโฟลเดอร์ของ service นั้น
   ```
   railway.cmd up --project <project> --environment <environment> --service <service> --detach
   ```
5. รอสถานะ deployment เป็น SUCCESS

## ตรวจว่าสำเร็จ
- `/health` ของ service แสดงเลข commit ใหม่
- ห้องทั้งหมดยังอยู่ และพนักงานเดิมยังใช้แหล่งข้อมูลเดิม (สคริปต์ `verify_live.py` / `verify_rooms.py`)
- ข้อมูลหลังรีสตาร์ตยังครบ

## ถ้าพลาด
- build ล้ม → deployment เดิมยังทำงานต่อ แก้แล้ว deploy ใหม่
- โมดูลใหม่ไม่ถูกรวมใน image → เพิ่มทั้งใน `Dockerfile` (COPY) และ `.dockerignore` (เป็น allowlist)

## ห้าม
- ห้ามแก้ตัวอ่านต้นทางเดิม (CHECKNAME2) และฐานข้อมูลของมัน
- `git push` อย่างเดียวไม่ใช่การ deploy
- ห้ามลบไฟล์สำรองเดิมเพื่อทำที่ว่าง
