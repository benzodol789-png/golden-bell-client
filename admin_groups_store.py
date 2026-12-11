"""Prepared per-person group settings. Never imports a network/client service.

No runtime reader consumes this file; it must not be promoted as a production
source-routing configuration. Catalogs contain only explicitly read metadata.
"""
import copy
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timedelta, timezone

DEPARTMENTS = ("ONLINE", "ONLINE ชั่วคราว", "OFFICE", "88OK")
PURPOSES = ("attendance", "activity", "idle")
MAX_CUSTOM_DEPARTMENTS = 30
MAX_DEPARTMENT_LENGTH = 40


def clean_department_name(value):
    """One admin-typed department label; built-in names keep their exact spelling."""
    if not isinstance(value, str):
        raise ValueError("กรุณาพิมพ์ชื่อแผนก")
    name = " ".join(value.split())
    if not name:
        raise ValueError("กรุณาพิมพ์ชื่อแผนก")
    if len(name) > MAX_DEPARTMENT_LENGTH or any(not ch.isprintable() for ch in name):
        raise ValueError(f"ชื่อแผนกยาวได้ไม่เกิน {MAX_DEPARTMENT_LENGTH} ตัวอักษร และห้ามมีอักขระพิเศษที่มองไม่เห็น")
    return name


def settings_dir():
    return Path(os.environ.get("APPDATA") or Path.home()) / "GoldenBell"


class PreviewStore:
    def __init__(self, path=None, catalog_path=None):
        self.path = Path(path) if path else settings_dir() / "admin-groups-draft.json"
        self.catalog_path = Path(catalog_path) if catalog_path else settings_dir() / "admin-groups-catalog.json"
        self.catalog = []
        self.accounts = []
        self.catalog_is_demo = True
        self.catalog_updated_at = "ยังไม่ได้โหลดกลุ่ม Telegram"
        self.data = self._empty()
        self.load()
        self._load_catalog()

    @staticmethod
    def _empty():
        return {"schema": 1, "preview_only": True, "departments": [], "groups": [], "assignments": [],
                "account": {"label": "ยังไม่ได้เชื่อมต่อ", "status": "preview"}}

    def load(self):
        if self.path.exists():
            if self.path.stat().st_size > 1024 * 1024:
                raise ValueError("ไฟล์ร่างใหญ่เกินกำหนด")
            self.data = self._validated(json.loads(self.path.read_text(encoding="utf-8")))
        return copy.deepcopy(self.data)

    def _load_catalog(self):
        # This is a locally copied metadata snapshot, never a Telegram session.
        if self.catalog_path.exists() and self.catalog_path.stat().st_size <= 2 * 1024 * 1024:
            try:
                snapshot = json.loads(self.catalog_path.read_text(encoding="utf-8"))
                accounts = [{"id": str(a["id"]), "label": str(a["label"]), "status": "cached"}
                            for a in snapshot["accounts"] if a.get("id") and a.get("label")]
                account_ids = {a["id"] for a in accounts}
                groups = [{"id": str(g["id"]), "title": str(g["title"]),
                           "account_id": str(g["account_id"]),
                           "account_label": str(g.get("account_label", "บัญชีที่บันทึกไว้"))}
                          for g in snapshot["groups"]
                          if g.get("id") and g.get("title") and str(g.get("account_id")) in account_ids]
                if groups and accounts:
                    self.catalog, self.accounts = groups, accounts
                    self.catalog_is_demo = False
                    captured = str(snapshot.get("captured_at", "ไม่ทราบเวลา"))
                    try:
                        captured = datetime.fromisoformat(captured.replace("Z", "+00:00")).astimezone(
                            timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M น.")
                    except ValueError:
                        captured = "ไม่ทราบเวลา"
                    self.catalog_updated_at = "รายการที่บันทึกไว้: " + captured
                    return
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
        self.accounts = []
        self.catalog = []

    @staticmethod
    def _validated(value):
        if not isinstance(value, dict) or value.get("preview_only") is not True or value.get("schema") != 1:
            raise ValueError("รองรับเฉพาะไฟล์ร่างการตั้งค่ากลุ่มเท่านั้น")
        result = PreviewStore._empty()
        groups, assignments = value.get("groups", []), value.get("assignments", [])
        custom = value.get("departments", [])
        if not isinstance(custom, list) or len(custom) > MAX_CUSTOM_DEPARTMENTS:
            raise ValueError("รายการแผนกไม่ถูกต้อง")
        known = {name.casefold() for name in DEPARTMENTS}
        for item in custom:
            name = clean_department_name(item)
            if name.casefold() in known:
                raise ValueError("มีแผนกชื่อนี้อยู่แล้ว")
            known.add(name.casefold())
            result["departments"].append(name)
        allowed = DEPARTMENTS + tuple(result["departments"])
        if not isinstance(groups, list) or not isinstance(assignments, list) or len(groups) > 500 or len(assignments) > 2000:
            raise ValueError("รูปแบบไฟล์ร่างไม่ถูกต้อง")
        seen = set()
        for group in groups:
            if not isinstance(group, dict):
                raise ValueError("ข้อมูลกลุ่มไม่ถูกต้อง")
            entry = {k: str(group.get(k, "")).strip() for k in ("id", "title", "department", "purpose", "account_id")}
            if not entry["id"] or not entry["title"] or not entry["account_id"] or entry["department"] not in allowed or entry["purpose"] not in PURPOSES:
                raise ValueError("กรุณาระบุแผนกและประเภทกลุ่มให้ครบ")
            # A chat cannot supply different departments, even through two accounts.
            for previous in result["groups"]:
                if previous["id"] == entry["id"] and previous["department"] != entry["department"]:
                    raise ValueError("กลุ่มนี้ถูกกำหนดให้แผนกอื่นแล้ว กรุณาลบการกำหนดเดิมก่อน")
            key = (entry["id"], entry["department"], entry["purpose"])
            if key not in seen:
                seen.add(key)
                result["groups"].append(entry)
        seen_names = set()
        person_group_departments = {}
        for assignment in assignments:
            if not isinstance(assignment, dict):
                raise ValueError("ข้อมูลพนักงานไม่ถูกต้อง")
            entry = {k: str(assignment.get(k, "")).strip() for k in ("name", "department", "policy")}
            if not entry["name"] or entry["department"] not in allowed or entry["policy"] not in ("manual", "verified_checkin"):
                raise ValueError("กรุณาระบุพนักงาน แผนก และวิธีย้ายให้ครบ")
            if entry["name"].casefold() in seen_names:
                raise ValueError("พนักงานแต่ละคนมีแผนกได้ครั้งละหนึ่งแผนก")
            seen_names.add(entry["name"].casefold())
            if "groups" in assignment:
                entry["groups"] = PreviewStore._person_groups(assignment["groups"])
                for group in entry["groups"].values():
                    if group is None:
                        continue
                    previous = person_group_departments.get(group["id"])
                    if previous is not None and previous != entry["department"]:
                        raise ValueError("กลุ่มเดียวกันถูกเลือกให้คนละแผนก กรุณาตรวจกลุ่มของคนที่กำลังแก้ไข")
                    person_group_departments[group["id"]] = entry["department"]
            result["assignments"].append(entry)
        # Deliberately drop arbitrary keys, including credentials or runtime data.
        return result

    @staticmethod
    def _person_groups(groups):
        if not isinstance(groups, dict) or set(groups) - set(PURPOSES):
            raise ValueError("ระบุได้เฉพาะกลุ่มเช็คชื่อ กิจกรรม และเตือนนิ่งของพนักงานคนนี้")
        result = {}
        for purpose in PURPOSES:
            group = groups.get(purpose)
            if group is None:
                result[purpose] = None
                continue
            if not isinstance(group, dict):
                raise ValueError("ข้อมูลกลุ่มของพนักงานไม่ถูกต้อง")
            entry = {}
            for key in ("id", "title", "account_id"):
                value = group.get(key)
                if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
                    raise ValueError("กรุณาเลือกกลุ่มจากรายการที่แสดง")
                entry[key] = str(value).strip()
            result[purpose] = entry
        return result

    def get_person(self, name):
        """Read this person's draft only; old department drafts imply no groups."""
        folded = str(name).strip().casefold()
        for assignment in self.data["assignments"]:
            if assignment["name"].casefold() == folded:
                result = copy.deepcopy(assignment)
                result.setdefault("groups", {purpose: None for purpose in PURPOSES})
                return result
        return None

    def departments(self):
        """Built-in departments first, then the admin's own additions in creation order."""
        return list(DEPARTMENTS) + list(self.data.get("departments", []))

    def add_department(self, name):
        name = clean_department_name(name)
        if name.casefold() in {item.casefold() for item in self.departments()}:
            raise ValueError("มีแผนกชื่อนี้อยู่แล้ว")
        if len(self.data.get("departments", [])) >= MAX_CUSTOM_DEPARTMENTS:
            raise ValueError(f"เพิ่มแผนกได้สูงสุด {MAX_CUSTOM_DEPARTMENTS} แผนก")
        candidate = copy.deepcopy(self.data)
        candidate.setdefault("departments", []).append(name)
        self._commit_draft(candidate)
        return name

    def remove_department(self, name):
        """Remove one admin-added, unused department; built-ins always remain."""
        if name in DEPARTMENTS:
            raise ValueError("แผนกหลักของระบบลบไม่ได้")
        if name not in self.data.get("departments", []):
            return False
        if any(group["department"] == name for group in self.data["groups"]):
            raise ValueError("แผนกนี้ยังมีกลุ่มอยู่ กรุณานำกลุ่มของแผนกนี้ออกก่อน")
        if any(person["department"] == name for person in self.data["assignments"]):
            raise ValueError("แผนกนี้ยังมีพนักงานอยู่ กรุณาเปลี่ยนแผนกของพนักงานก่อน")
        candidate = copy.deepcopy(self.data)
        candidate["departments"] = [item for item in candidate["departments"] if item != name]
        self._commit_draft(candidate)
        return True

    def sync_group_titles(self, catalog=None):
        """Copy renamed titles from a fresh Telegram read; IDs and choices never change.

        Only an exact chat ID + account match updates a saved label. Groups that
        are missing from the fresh read keep their previous title.
        """
        catalog = self.catalog if catalog is None else catalog
        if not getattr(self, "catalog_is_live", False):
            return 0
        titles = {}
        for item in catalog or []:
            if isinstance(item, dict) and item.get("id") and str(item.get("title", "")).strip():
                titles[(str(item["id"]), str(item.get("account_id", "")))] = str(item["title"]).strip()
        candidate = copy.deepcopy(self.data)
        changed = 0
        saved = list(candidate["groups"])
        for person in candidate["assignments"]:
            saved.extend(group for group in (person.get("groups") or {}).values() if group)
        for group in saved:
            title = titles.get((group["id"], group["account_id"]))
            if title and title != group["title"]:
                group["title"] = title
                changed += 1
        if changed:
            self._commit_draft(candidate)
        return changed

    def registered_groups(self, department=None, purpose=None):
        """Only explicit program options; the Telegram dialog catalog is separate."""
        return copy.deepcopy([group for group in self.data["groups"]
                              if (department is None or group["department"] == department)
                              and (purpose is None or group["purpose"] == purpose)])

    def _commit_draft(self, candidate):
        cleaned = self._validated(candidate)
        previous = self.data
        try:
            self.data = cleaned
            self.save()
        except Exception:
            self.data = previous
            raise

    def register_group(self, group, department, purpose):
        """Explicitly add one group verified in this login's catalog, without moving staff."""
        if not getattr(self, "catalog_is_live", False) or not isinstance(group, dict):
            raise ValueError("กรุณาล็อกอิน Telegram และโหลดรายชื่อกลุ่มก่อนเพิ่ม")
        matches = [item for item in self.catalog if all(str(item.get(key, "")) == str(group.get(key, ""))
                   for key in ("id", "title", "account_id"))]
        if len(matches) != 1:
            raise ValueError("ไม่พบกลุ่มนี้ในรายการ Telegram ล่าสุด กรุณาโหลดใหม่")
        entry = {key: str(matches[0][key]) for key in ("id", "title", "account_id")}
        entry.update(department=department, purpose=purpose)
        candidate = copy.deepcopy(self.data)
        for index, existing in enumerate(candidate["groups"]):
            if all(existing[key] == entry[key] for key in ("id", "department", "purpose")):
                if existing["account_id"] != entry["account_id"] and self._group_in_use(existing):
                    raise ValueError("กลุ่มนี้มีพนักงานใช้งานอยู่ กรุณาตรวจบัญชีที่ใช้ดึงข้อมูลก่อนเปลี่ยน")
                candidate["groups"][index] = entry
                break
        else:
            candidate["groups"].append(entry)
        self._commit_draft(candidate)
        return copy.deepcopy(entry)

    def _group_in_use(self, group):
        return any(person.get("department") == group["department"] and
                   (person.get("groups", {}).get(group["purpose"]) or {}).get("id") == group["id"]
                   for person in self.data["assignments"])

    def remove_registered_group(self, group_id, department, purpose):
        selected = [group for group in self.data["groups"] if group["id"] == str(group_id)
                    and group["department"] == department and group["purpose"] == purpose]
        if not selected:
            return False
        if any(self._group_in_use(group) for group in selected):
            raise ValueError("มีพนักงานเลือกใช้กลุ่มนี้อยู่ กรุณาเปลี่ยนกลุ่มของคนนั้นก่อนลบ")
        candidate = copy.deepcopy(self.data)
        candidate["groups"] = [group for group in candidate["groups"] if group not in selected]
        self._commit_draft(candidate)
        return True

    def assign_registered_person(self, name, department, groups, policy="manual"):
        """Employee choices must come from the administrator's registered options."""
        selected = self._person_groups(groups)
        for purpose, group in selected.items():
            if group is None:
                continue
            matches = [item for item in self.registered_groups(department, purpose)
                       if item["id"] == group["id"] and item["account_id"] == group["account_id"]]
            if len(matches) != 1:
                raise ValueError("กลุ่มที่เลือกยังไม่ได้เพิ่มไว้สำหรับแผนกและประเภทนี้ กรุณาให้แอดมินเพิ่มกลุ่มก่อน")
            selected[purpose] = {key: matches[0][key] for key in ("id", "title", "account_id")}
        return self.assign_person(name, department, selected, policy)

    def assign_person(self, name, department, groups, policy="manual"):
        """Atomically replace one person's entire source set, preserving everyone else.

        The caller sends the whole group selection; missing purposes become None.
        No room, global department template or other person's values are consulted.
        """
        if not isinstance(name, str) or not name.strip():
            raise ValueError("กรุณาเลือกพนักงานก่อนบันทึก")
        name = name.strip()
        candidate = copy.deepcopy(self.data)
        person = {"name": name, "department": department, "policy": policy,
                  "groups": self._person_groups(groups)}
        for index, assignment in enumerate(candidate["assignments"]):
            if assignment["name"].casefold() == name.casefold():
                person["name"] = assignment["name"]
                candidate["assignments"][index] = person
                break
        else:
            candidate["assignments"].append(person)
        cleaned = self._validated(candidate)
        previous = self.data
        try:
            self.data = cleaned
            self.save()
        except Exception:
            self.data = previous
            raise
        return self.get_person(name)

    def save(self):
        cleaned = self._validated(self.data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".admin-draft-", suffix=".tmp", delete=False) as f:
                temp_path = Path(f.name)
                json.dump(cleaned, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, self.path)
            self.data = cleaned
        finally:
            if temp_path and temp_path.exists():
                temp_path.unlink()

