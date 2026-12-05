"""Public entry cannot open demo people or permit an unvalidated draft target."""
import unittest
from unittest.mock import patch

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


if __name__ == '__main__':
    unittest.main()
