"""Mixed-shift rows and the employee tray use the person's round, without Tk."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock


def functions(filename):
    source = Path(__file__).resolve().parents[1] / filename
    names = {"_attendance_round", "_attendance_heading", "_rounds_cell", "_my_checkin_note", "render_my_checkin"}
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    context = {"status_info": {"round": 3, "people": {}}, "state": {"room": "Fixture", "name": "Fixture"},
        "ROUND_OFF_TEXT": {"offshift": "ไม่ใช่กะนี้", "holiday": "วันหยุด", "dayoff": "วันลา"},
        "ROUND_COLOR": {key: key for key in ("green", "red", "gray", "unknown")},
        "C": {key: key for key in ("muted", "green", "red", "amber", "gold", "gold_light", "text", "card_dark")},
        "_dots_image": Mock(return_value="dots"), "my_dots": Mock(), "my_note": Mock(),
        "update_tray": Mock(), "F_SMALL": "font"}
    exec(compile(ast.Module(nodes, type_ignores=[]), str(source), "exec"), context)
    return context


class PersonalRoundTests(unittest.TestCase):
    def test_mixed_rows_choose_each_own_time_and_old_server_keeps_fallback(self):
        for filename in ("student.py", "admin.py"):
            with self.subTest(filename=filename):
                c = functions(filename)
                row = {"match": "ok", "rounds": ["green", "red", "gray"], "times": ["11:05", "15:04", "22:00"]}
                self.assertEqual(c["_rounds_cell"](row)[1], "  22:00")
                self.assertEqual(c["_rounds_cell"](dict(row, attendance_current_round=1))[1], "  11:05")
                self.assertEqual(c["_rounds_cell"](dict(row, attendance_current_round=2))[1], "  15:04")
                self.assertIn("รอบ 3", c["_attendance_heading"]())
                c["status_info"]["people"] = {"middle": dict(row, attendance_current_round=2), "legacy": row}
                self.assertIn("รอบของแต่ละคน", c["_attendance_heading"]())

    def test_no_announcement_or_malformed_person_round_never_uses_last_round_time(self):
        for filename in ("student.py", "admin.py"):
            c = functions(filename)
            for value in (0, None, True, -1, 4, "2"):
                row = {"match": "ok", "rounds": ["gray"] * 3, "times": ["11:05", "15:04", "22:00"],
                       "attendance_current_round": value}
                with self.subTest(filename=filename, value=value):
                    self.assertEqual(c["_attendance_round"](row), 0)
                    self.assertEqual(c["_rounds_cell"](row)[1], "")

    def test_personal_round_drives_employee_note_highlight_and_tray_without_popup(self):
        c = functions("student.py")
        row = {"match": "ok", "rounds": ["green", "red", "gray"], "times": ["11:05", "", ""],
               "attendance_current_round": 2}
        c["status_info"]["people"]["Fixture"] = row
        c["render_my_checkin"]()
        self.assertEqual(c["state"]["my_round"], (2, "red"))
        self.assertIn("รอบ 2", c["my_note"].config.call_args.kwargs["text"])
        highlights = [call for call in c["my_dots"].create_oval.call_args_list if call.kwargs.get("width") == 2]
        self.assertEqual(len(highlights), 1)
        self.assertEqual(highlights[0].args[0], 165)  # Middle circle, not global room round3.
        c["my_dots"].reset_mock()
        row["attendance_current_round"] = 0
        c["render_my_checkin"]()
        self.assertEqual(c["state"]["my_round"], (0, ""))
        self.assertIn("ยังไม่มีประกาศ", c["my_note"].config.call_args.kwargs["text"])
        self.assertFalse(any(call.kwargs.get("width") == 2 for call in c["my_dots"].create_oval.call_args_list))
        row.update(rounds=["unknown"] * 3, attendance_available=False)
        c["render_my_checkin"]()
        self.assertIn("ยังไม่ทราบรอบ", c["my_note"].config.call_args.kwargs["text"])
        self.assertEqual(c["state"]["my_round"], (0, ""))


if __name__ == "__main__":
    unittest.main()
