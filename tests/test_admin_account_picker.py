"""The account picker only passes one chosen row on; the owner window confirms and binds it."""
import copy
from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from admin_account_picker import AccountPicker, name_hit
from admin_groups_preview import DepartmentManager
from admin_groups_store import PreviewStore
from person_source_api import MAX_ACCOUNTS, PersonSourceError


ROWS = [{'user_id': '1', 'username': 'Omega ทดสอบ', 'photo': '15/12 18:26', 'activity': None},
        {'user_id': '2', 'username': 'Beta', 'photo': None, 'activity': '15/12 17:00'}]
GROUPS = {'attendance': {'id': '-1001111111111', 'title': 'Attendance', 'account_id': 'account1'},
          'activity': {'id': '-1002222222222', 'title': 'Activity', 'account_id': 'account1'}}


class TkTestCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk unavailable: {error}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    @staticmethod
    def names(picker):
        return [picker.tree.item(row)['values'][0] for row in picker.tree.get_children()]


class AccountPickerTests(TkTestCase):
    def picker(self, **shown):
        self.use, self.search = Mock(), Mock()
        picker = AccountPicker(self.root, 'TEST-ALPHA-SITE', self.use, self.search)
        picker.show(ROWS, **shown)
        return picker

    def test_rows_show_both_times_and_typing_filters_by_name(self):
        picker = self.picker()
        self.assertEqual([picker.tree.item(row)['values'] for row in picker.tree.get_children()],
                         [['Omega ทดสอบ', '15/12 18:26', '–'], ['Beta', '–', '15/12 17:00']])
        picker.query.set('ทดสอบ')
        self.assertEqual(self.names(picker), ['Omega ทดสอบ'])
        picker.query.set('')
        self.assertEqual(self.names(picker), ['Omega ทดสอบ', 'Beta'])

    def test_an_employee_name_that_hides_every_account_is_answered_with_what_to_type(self):
        for limited in (False, True):
            with self.subTest(limited=limited):
                picker = self.picker(limited=limited)
                picker.query.set('AMOL-OMEGA-SITE3')
                self.assertEqual(self.names(picker), [])
                self.assertIn('พิมพ์แค่ชื่อ', picker.note.get())
                picker.query.set('omega')
                self.assertEqual(self.names(picker), ['Omega ทดสอบ'])

    def test_a_name_is_found_whatever_dashes_spaces_hours_or_letters_are_typed(self):
        for typed, listed in (('ft-bravo-site9', 'FT - BRAVO – SITE9 (08.00-20.00)'),
                              ('AMOL BRAVO SITE3', 'AMOL-BRAVO-SITE3'),
                              ('AMOL-BRAVO-SITE3 (09.00-21.00)', 'AMOL-BRAVO-SITE3'),  # Bot names lose their hours.
                              ('bravo', '𝗔𝗠-𝗕𝗥𝗔𝗩𝗢-𝗦𝗜𝗧𝗘𝟯'),
                              ('am-ทดสอบ', 'AM ทดสอบ 🦋'),
                              ('AMOL-BRAVO-SITE3 (09.00-21.00)', 'AMOL-BRAVO-SITE3 OFF'),
                              ('AMOL-BRAVO-SITE3 〚 20:00 ➼ 8:00 น. 〛', 'AMOL BRAVO SITE3 ลา'),
                              ('AMOL-BRAVO-SITE3', 'Bravo'),  # The employee name typed in full, a nickname listed.
                              ('AMOL-BRAVO-SITE3 (08.00-20.00)', 'Bravo (08.00-20.00)'),
                              ('AMOL-BRAVO-SITE3', 'Bravo \u2764\ufe0f'),  # A heart ends in an invisible selector.
                              ('Bravo \u2764\ufe0f (08.00-20.00)', 'OD-Bravo-SITE3'),
                              ('OD-หมู 11:00-23:00', 'หมู'),  # The vowel before the hours belongs to the name.
                              ('Bravo 1\ufe0f\u20e3 (08.00-20.00)', 'AM-Bravo-1'),  # A digit drawn as a key.
                              ('BRAVO 0800-2000', 'AM-BRAVO (08.00-20.00)'),
                              ('OmegaNight', 'TT Omega Night'), ('น้องตัวอย่าง', 'น้อง ตัวอย่าง'),
                              ('08:00-20:00', 'Beta (08.00-20.00)')):
            with self.subTest(typed=typed, listed=listed):
                self.assertTrue(name_hit(typed, listed))
        for typed, listed in (('ft-bravo-site8', 'FT - BRAVO – SITE9'), ('น้อง', 'AM-นก-องุ่น'),
                              ('OD-หมู 11:00-23:00', 'OD-หมวย-SITE3'), ('200', 'Beta (08.00-20.00)'),
                              ('-', 'Beta'), ('Beta', '🦋'), ('08.00-20.00', 'Beta'), ('ta', 'AT-Alpha')):
            with self.subTest(typed=typed, listed=listed):
                self.assertFalse(name_hit(typed, listed))

    def test_an_account_stays_listed_at_every_key_press_of_its_name(self):
        typed = 'OmegaNight (08.00-20.00)'
        for end in range(1, len(typed) + 1):
            with self.subTest(typed=typed[:end]):
                self.assertTrue(name_hit(typed[:end], 'TT Omega Night (08.00-20.00)'))

    def test_invisible_characters_in_a_pasted_name_are_ignored(self):
        picker = self.picker(limited=True)
        picker.query.set('Ome\u200bga ทดสอบ\u200d')
        self.assertEqual(self.names(picker), ['Omega ทดสอบ'])
        picker.search_button.invoke()
        self.search.assert_called_once_with('Omega ทดสอบ')
        picker.query.set('\u200b ')
        picker.search_button.invoke()
        self.search.assert_called_once()

    def test_a_long_text_pasted_by_mistake_is_cut_to_the_length_of_a_name(self):
        picker = self.picker(limited=True)
        picker.query.set('=' * 5000)
        picker.search_button.invoke()
        self.search.assert_called_once_with('=' * 256)

    def test_only_the_selected_account_is_passed_to_the_owner(self):
        picker = self.picker()
        picker.use_button.invoke()
        self.use.assert_not_called()
        self.assertIn('เลือกบัญชี', picker.note.get())
        picker.query.set(' beta ')
        picker.tree.selection_set(picker.tree.get_children()[0])
        picker.use_button.invoke()
        self.use.assert_called_once_with(ROWS[1], parent=picker)

    def test_filtering_away_the_selected_account_also_drops_the_selection(self):
        picker = self.picker()
        picker.tree.selection_set('1')
        picker.query.set('beta')
        picker.use_button.invoke()
        self.use.assert_not_called()

    def test_a_running_request_blocks_both_actions_and_keeps_the_choice(self):
        picker = self.picker(limited=True)
        picker.query.set('omega')
        picker.tree.selection_set('1')
        picker.show(copy.deepcopy(ROWS), limited=True, busy=True, note='กำลังค้นในกลุ่ม…')
        picker.use_button.invoke()
        picker.search_button.invoke()
        picker.choose()  # A double click does not go through the button.
        self.use.assert_not_called()
        self.search.assert_not_called()
        picker.query.set('omeg')
        self.assertEqual(picker.note.get(), 'กำลังค้นในกลุ่ม…')
        picker.tree.selection_set('1')
        picker.show(copy.deepcopy(ROWS), limited=True, note='อ่านไม่สำเร็จ')
        self.assertEqual(picker.note.get(), 'อ่านไม่สำเร็จ')
        picker.use_button.invoke()
        picker.search_button.invoke()
        self.use.assert_called_once()
        self.search.assert_called_once_with('omeg')

    def test_group_search_is_offered_only_for_a_limited_reader_list(self):
        picker = self.picker()
        self.assertEqual(picker.search_button.winfo_manager(), '')
        self.assertIn('2 บัญชี', picker.note.get())
        picker.show(ROWS, limited=True)
        self.assertNotEqual(picker.search_button.winfo_manager(), '')
        self.assertIn('ค้นในกลุ่ม', picker.note.get())
        picker.query.set('   ')
        picker.search_button.invoke()
        self.search.assert_not_called()
        picker.query.set(' Omega ')
        picker.search_button.invoke()
        self.search.assert_called_once_with(' Omega ')

    def test_unusual_telegram_names_are_shown_and_returned_unchanged(self):
        names = ['{brace', '[exit] $x "q" \\', '00123', 'AM-ก้อย-TT 〚 08.00 ➼ 20.00 〛', '🦋']
        rows = [{'user_id': str(index), 'username': name, 'photo': '15/12 18:26', 'activity': None}
                for index, name in enumerate(names, 1)]
        picker = self.picker()
        picker.show(rows)
        for row in rows:
            with self.subTest(name=row['username']):
                self.assertEqual(picker.tree.set(row['user_id'], 'username'), row['username'])
                picker.tree.selection_set(row['user_id'])
                picker.use_button.invoke()
                self.assertEqual(self.use.call_args.args, (row,))


class ManagerPickTests(TkTestCase):
    def manager(self, api, **options):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = PreviewStore(Path(temporary.name) / 'draft.json', Path(temporary.name) / 'catalog.json')
        window = DepartmentManager(self.root, store, person={'name': 'TEST-ALPHA-SITE', 'identity': 'sid', 'room': 'Room'},
                                   can_save=lambda: True, source_api=api, **options)
        window._runtime_loaded = window._explicit_edit = True
        window._confirmed_purposes = {'attendance', 'activity'}
        window.groups.update(copy.deepcopy(GROUPS))
        return window

    def offered(self, api, *names, **options):
        """A window whose employee name matched nobody, with its account picker open."""
        window = self.manager(api, **options)
        window._accept_inspection(self.inspection(*names))
        window.choose_button.invoke()
        return window, window._picker

    @staticmethod
    def settle(window):
        while window._busy:
            result = window._results.get(timeout=3)
            window._results.put(result)
            window._poll_results()

    @staticmethod
    def pick(picker, user_id, answer=True):
        """Select a row and press the button; the returned mock is the question to the admin."""
        picker.tree.selection_set(user_id)
        with patch('admin_groups_preview.messagebox.askyesno', return_value=answer) as ask:
            picker.use_button.invoke()
        return ask

    @staticmethod
    def inspection(*names):
        return {'account_id': 'account1',
                'groups': {key: {'id': value['id'], 'title': value['title']} for key, value in GROUPS.items()},
                'candidates': [{'user_id': str(index), 'username': name, 'evidence': [
                    {'purpose': 'attendance', 'chat_id': GROUPS['attendance']['id'], 'message_id': index,
                     'at': '2026-12-15T11:26:10+00:00'}]} for index, name in enumerate(names, 1)]}

    def bound(self, user_id, username):
        return {'revision': 'rev-1', 'binding': {
            'name': 'TEST-ALPHA-SITE', 'key': 'test-alpha-site', 'revision': 'rev-1', 'telegram_user_id': user_id,
            'source_username': username, 'groups': self.inspection()['groups']}}

    def test_a_full_reader_list_can_be_searched_in_the_groups(self):
        api = Mock()
        window, picker = self.offered(api, *(f'Person {index}' for index in range(MAX_ACCOUNTS)))
        self.assertNotEqual(picker.search_button.winfo_manager(), '')
        answer = threading.Event()
        def inspect(*_args, **_kwargs):
            answer.wait(3)
            return self.inspection('Omega ทดสอบ')
        api.inspect.side_effect = inspect
        picker.query.set('Omega')
        picker.search_button.invoke()
        self.assertEqual(picker.use_button.cget('state'), 'disabled')
        self.assertIn('กำลังค้น', picker.note.get())
        answer.set()
        self.settle(window)
        self.assertEqual(api.inspect.call_args.kwargs, {'search': 'Omega'})
        self.assertEqual(self.names(picker), ['Omega ทดสอบ'])
        self.assertEqual(picker.use_button.cget('state'), 'normal')
        self.assertEqual(picker.search_button.winfo_manager(), '')
        for typed, missing in ((' omega-ทดสอบ ', False), ('Zeta', True)):
            window._search_accounts(typed)
            self.settle(window)
            self.assertEqual('ไม่พบ' in picker.note.get(), missing)
        picker.destroy()
        window.choose_button.invoke()
        self.assertIn('1 บัญชี', window._picker.note.get())  # Not the previous search's answer.

    def test_not_found_name_lets_the_admin_pick_and_bind_one_account(self):
        inspection = self.inspection('Omega ทดสอบ')
        api = Mock()
        api.apply_account.return_value = self.bound('1', 'Omega ทดสอบ')
        window = self.manager(api)
        self.assertEqual(window.choose_button.winfo_manager(), '')
        window._accept_inspection(inspection)
        self.assertEqual(window.choose_button.winfo_manager(), 'pack')
        self.assertIs(window.choose_button.master, window.retry_button.master)  # Visible without scrolling.
        window.choose_button.invoke()
        picker = window._picker
        window.choose_button.invoke()
        self.assertIs(window._picker, picker)
        picker.destroy()
        window.choose_button.invoke()
        picker = window._picker
        self.assertEqual(self.names(picker), ['Omega ทดสอบ'])
        ask = self.pick(picker, '1')
        self.assertIs(ask.call_args.kwargs['parent'], picker)
        self.assertIn('15/12 18:26', ask.call_args.args[1])  # Tells two accounts with one name apart.
        self.settle(window)
        picked = api.apply_account.call_args.args[3]
        self.assertEqual((picked['user_id'], picked['username']), ('1', 'Omega ทดสอบ'))
        self.assertIn('Omega ทดสอบ', window.active_status.get())
        self.assertFalse(picker.winfo_exists())
        self.assertEqual(window.choose_button.winfo_manager(), '')
        api.apply.assert_not_called()

    def test_a_pick_that_changed_nothing_keeps_the_list_for_another_try(self):
        for code, reason in (('rate_limited', 'รอสักครู่'), ('invalid_state', 'รอสักครู่'),
                             ('service_busy', 'รอสักครู่'), ('account_conflict', 'พนักงานคนอื่น')):
            with self.subTest(code=code):
                api = Mock()
                api.apply_account.side_effect = [PersonSourceError(code), self.bound('1', 'Omega ทดสอบ')]
                window, picker = self.offered(api, 'Omega ทดสอบ', 'Beta')
                self.pick(picker, '1')
                self.settle(window)
                self.assertIn(reason, picker.note.get())
                self.assertEqual(picker.tree.selection(), ('1',))
                self.pick(picker, '1')
                self.settle(window)
                self.assertEqual(window._runtime_binding['telegram_user_id'], '1')
                self.assertFalse(picker.winfo_exists())

    def test_the_picker_says_when_the_employee_or_the_connection_is_gone(self):
        api = Mock()
        # The employee came back with the name typed another way and already has this account: nobody has to release it.
        window, picker = self.offered(api, 'Omega ทดสอบ', room_people=lambda: {'test-alpha-site': {'user_id': '1'}})
        window._can_save = lambda: False
        self.pick(picker, '1')
        self.assertEqual(picker.note.get(), str(PersonSourceError('stale_target')))
        api.apply_account.assert_not_called()

    def test_an_account_of_someone_else_in_the_room_is_refused_by_name(self):
        api = Mock()
        people = {'TEST-ALPHA-SITE': {'user_id': '1'}, 'TEST-BETA-SITE': {'user_id': '2'},
                  'TEST-GAMMA-SITE': {'match': 'none'}}
        window, picker = self.offered(api, 'Omega ทดสอบ', 'Beta', room_people=lambda: people)
        self.pick(picker, '2').assert_not_called()
        for words in ('TEST-BETA-SITE', 'บัญชี Beta '):  # Both names: the message stays when another row is selected.
            self.assertIn(words, picker.note.get())
        self.pick(picker, '1', answer=False).assert_called_once()  # The person's own account may be picked again.
        people = {}  # The other person went back to the original source.
        self.pick(picker, '2', answer=False).assert_called_once()
        api.apply_account.assert_not_called()

    def test_an_account_given_to_someone_else_while_the_question_was_open_is_not_bound(self):
        api, people = Mock(), {}
        api.apply_account.return_value = self.bound('1', 'Omega ทดสอบ')
        window, picker = self.offered(api, 'Omega ทดสอบ', room_people=lambda: people)
        picker.tree.selection_set('1')
        def another_admin_is_faster(*_args, **_kwargs):
            people['TEST-BETA-SITE'] = {'user_id': '1'}
            return True
        with patch('admin_groups_preview.messagebox.askyesno', side_effect=another_admin_is_faster):
            picker.use_button.invoke()
        self.settle(window)
        api.apply_account.assert_not_called()
        self.assertIn('TEST-BETA-SITE', picker.note.get())

    def test_a_found_account_of_someone_else_in_the_room_is_not_bound_either(self):
        api = Mock()
        api.apply.return_value = self.bound('1', 'TEST-ALPHA-SITE')
        people = {'TEST-BETA-SITE': {'user_id': '1'}}
        window = self.manager(api, room_people=lambda: people)
        for binding in (self.bound('9', 'Gamma')['binding'], None):  # Already bound to another account, or not bound.
            window._runtime_binding = binding
            window._accept_inspection(self.inspection('TEST-ALPHA-SITE'))
            self.assertFalse(window._busy)
            for text in (window.match_status.get(), window.feedback.get()):
                self.assertIn('TEST-BETA-SITE', text)
                self.assertIn('เลือกบัญชีเอง', text)  # The real account may have another name.
        api.apply.assert_not_called()
        self.assertEqual(window.retry_button.cget('state'), 'normal')
        self.assertEqual(window.choose_button.winfo_manager(), 'pack')
        people = {}
        window._accept_inspection(self.inspection('TEST-ALPHA-SITE'))
        self.settle(window)
        self.assertEqual(window._runtime_binding['telegram_user_id'], '1')

    def test_an_account_the_person_already_uses_is_never_refused(self):
        # Two names can share one account when it was bound through two Telegram logins.
        api = Mock()
        api.apply.return_value = self.bound('1', 'TEST-ALPHA-SITE')
        window = self.manager(api, room_people=lambda: {'TEST-BETA-SITE': {'user_id': '1'}})
        window._runtime_binding = self.bound('1', 'TEST-ALPHA-SITE')['binding']
        window._accept_inspection(self.inspection('Omega ทดสอบ'))
        window.choose_button.invoke()
        self.pick(window._picker, '1', answer=False).assert_called_once()
        window._accept_inspection(self.inspection('TEST-ALPHA-SITE'))
        self.settle(window)
        api.apply.assert_called_once()


if __name__ == "__main__":
    unittest.main()
