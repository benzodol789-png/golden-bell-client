"""Exercise lobby pointer selection without importing Tk or opening a connection."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "admin.py"


class RoomEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = {"require_connection", "enter_selected_room", "enter_room_on_double_click"}
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        cls.code = compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec")

    def setUp(self):
        self.selected = ["old-row"]
        self.tree = Mock()
        self.tree.identify_region.return_value = "cell"
        self.tree.identify_row.return_value = "clicked-row"
        self.tree.selection.side_effect = lambda: tuple(self.selected)
        self.tree.selection_set.side_effect = lambda row: self.selected.__setitem__(slice(None), [row])
        self.tree.item.side_effect = lambda row, option: {"old-row": ("Room A",), "clicked-row": ("Room B",)}[row]
        self.sio, self.messagebox = Mock(), Mock()
        self.state = {"connected": True}
        self.ns = {"state": self.state, "room_tree": self.tree,
                   "sio": self.sio, "messagebox": self.messagebox,
                   "_clear_member_rows": Mock()}
        exec(self.code, self.ns)
        self.event = SimpleNamespace(x=25, y=70)

    def test_double_click_joins_clicked_room_instead_of_previous_selection(self):
        self.assertEqual(self.ns["enter_room_on_double_click"](self.event), "break")
        self.tree.focus.assert_called_once_with("clicked-row")
        self.sio.emit.assert_called_once_with("join_room_admin", "Room B")

    def test_header_separator_and_blank_area_never_join_previous_selection(self):
        for region in ("heading", "separator", "nothing"):
            with self.subTest(region=region):
                self.tree.identify_region.return_value = region
                self.ns["enter_room_on_double_click"](self.event)
        self.tree.selection_set.assert_not_called()
        self.sio.emit.assert_not_called()

    def test_empty_row_hit_never_joins_previous_selection(self):
        self.tree.identify_row.return_value = ""
        self.ns["enter_room_on_double_click"](self.event)
        self.tree.selection_set.assert_not_called()
        self.sio.emit.assert_not_called()

    def test_disconnected_double_click_uses_existing_connection_guard(self):
        self.state["connected"] = False
        self.ns["enter_room_on_double_click"](self.event)
        self.messagebox.showwarning.assert_called_once()
        self.sio.emit.assert_not_called()

    def test_existing_button_flow_still_joins_selected_room(self):
        self.ns["enter_selected_room"]()
        self.sio.emit.assert_called_once_with("join_room_admin", "Room A")


if __name__ == "__main__":
    unittest.main()
