"""Public entry cannot open demo people or permit an unvalidated draft target."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from admin_groups_preview import open_manager


class RealPersonEntryTests(unittest.TestCase):
    def test_missing_or_malformed_target_never_opens_a_window(self):
        for target in (None, {}, {'name': 'Fixture'}, {'identity': 'sid'}, 'not-a-person'):
            with self.subTest(target=target), patch('admin_groups_preview.DepartmentManager') as window:
                with self.assertRaises(ValueError):
                    open_manager(object(), person=target, can_save=lambda: True)
                window.assert_not_called()

    def test_target_without_current_roster_validator_never_opens(self):
        with patch('admin_groups_preview.DepartmentManager') as window:
            with self.assertRaises(ValueError):
                open_manager(object(), person={'name': 'Fixture', 'identity': 'sid', 'room': 'Fixture'})
            window.assert_not_called()

    def test_the_person_window_always_sees_the_accounts_now_used_in_the_room(self):
        path = Path(__file__).resolve().parents[1] / 'admin.py'
        entry = next(node for node in ast.parse(path.read_text('utf-8-sig')).body
                     if isinstance(node, ast.FunctionDef) and node.name == 'open_member_groups')
        status = {'people': {}}
        target = {'name': 'Fixture', 'identity': 'sid', 'room': 'Fixture'}
        scope = {'state': {}, 'status_info': status, 'root': Mock(), 'sio': Mock(), 'messagebox': Mock(),
                 'update_admin_name': Mock(), 'selected_target': Mock(return_value=target),
                 'target_is_current': Mock(return_value=True), 'open_manager': open_manager}
        exec(compile(ast.Module(body=[entry], type_ignores=[]), str(path), 'exec'), scope)
        with patch('admin_groups_preview.get_shared_store'), patch.dict('admin_groups_preview._windows'), \
                patch('admin_groups_preview.DepartmentManager') as window:
            scope['open_member_groups']('sid')
        status['people'] = {'Other': {'user_id': '7'}}  # Each status push replaces the dictionary.
        self.assertEqual(window.call_args.args[-1](), status['people'])


if __name__ == '__main__':
    unittest.main()
