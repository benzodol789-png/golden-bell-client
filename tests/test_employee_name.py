"""The employee name must reach the server without invisible characters.

Run with: py -3 -m unittest discover -s tests -p test_employee_name.py -v
Only selected AST function definitions of student.py are loaded; the app never starts.
"""
import ast
import os
from pathlib import Path
import re
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "student.py"
FUNCTIONS = {"clean_name", "load_saved_name", "entry_name"}


class EmployeeNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SOURCE.read_text(encoding="utf-8-sig")
        tree = ast.parse(cls.text)
        functions = [node for node in tree.body
                     if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS]
        if {node.name for node in functions} != FUNCTIONS:
            raise AssertionError(f"Expected name functions missing from {SOURCE}")
        cls.code = compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec")

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "user.txt")
        self.ns = {"os": os, "name_store_path": lambda create=True: self.path}
        exec(self.code, self.ns)

    def tearDown(self):
        self.folder.cleanup()

    def test_invisible_characters_before_after_and_inside_are_removed(self):
        clean = self.ns["clean_name"]
        samples = {
            "ALPHA\x00": "ALPHA", "\x00\x00\x00\x00ODOL-ALPHA-12WIN" + "\x00" * 11: "ODOL-ALPHA-12WIN",
            "\x00ALPHA": "ALPHA", "AL\u200bPHA\u2063": "ALPHA", "\ufeffALPHA\r\n": "ALPHA",
            " ALPHA\u00a0BETA ": "ALPHA BETA", "\x00\u200d": "",
        }
        for raw, expected in samples.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean(raw), expected)
                self.assertTrue(all(ch.isprintable() for ch in clean(raw)))

    def test_visible_names_are_left_exactly_as_typed(self):
        for name in ("ALPHA", "FT-ALPHA-TT-789BET (08.00-20.00)", "ODOL-ALPHA-GH789💦", "อัลฟา", "ALPHA BETA"):
            with self.subTest(name=name):
                self.assertEqual(self.ns["clean_name"](name), name)

    def test_non_text_is_empty(self):
        self.assertEqual(self.ns["clean_name"](None), "")

    def test_saved_name_file_with_nul_padding_loads_clean(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("GAMMA" + "\x00" * 6)
        self.assertEqual(self.ns["load_saved_name"](), "GAMMA")

    def test_missing_saved_name_is_empty(self):
        self.assertEqual(self.ns["load_saved_name"](), "")

    def test_every_read_of_the_name_box_is_cleaned(self):
        reads = [line.strip() for line in self.text.splitlines() if "name_entry.get()" in line]
        self.assertTrue(reads)
        for line in reads:
            with self.subTest(line=line):
                self.assertRegex(line, r"clean_name\(")
        self.assertIsNone(re.search(r"name_entry\.get\(\)\.strip\(\)", self.text))


if __name__ == "__main__":
    unittest.main()
