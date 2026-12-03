"""Exercise real admin handlers without starting Tk, threads, or Socket.IO."""
import ast
import copy
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from test_room_controls import FakeTree


SOURCE = Path(__file__).resolve().parents[1] / 'admin.py'
FUNCTIONS = {'require_connection', 'require_admin_name', '_clear_member_rows',
             '_room_action_current', 'require_room_ready', 'check_selected', '_send_check',
             'cancel_selected', '_send_cancel', 'disconnect', 'connect', 'on_joined',
             'on_left', 'on_room_state', 'on_members_status', 'render_members',
             '_apply_room_state', '_apply_member_status', 'create_room', '_attendance_heading'}


class Queue:
    def __init__(self):
        self.pending = []

    def after(self, delay, callback, *args):
        self.pending.append((delay, callback, args))

    def flush(self, delay=0):
        while any(item[0] == delay for item in self.pending):
            index = next(i for i, item in enumerate(self.pending) if item[0] == delay)
            _, callback, args = self.pending.pop(index)
            callback(*args)


class AdminReconnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        parsed = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
        nodes = [n for n in parsed.body if isinstance(n, ast.FunctionDef) and n.name in FUNCTIONS]
        if {n.name for n in nodes} != FUNCTIONS:
            raise AssertionError('Missing tested admin function')
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec')

    def setUp(self):
        self.member = {'sid': 'old-sid', 'name': 'FICTIONAL', 'status': 'wait', 'time': ''}
        self.data = {'room': 'Room A', 'admins': 1, 'members': [self.member], 'call_timeout': 600}
        self.state = {'connected': True, 'room': 'Room A', 'join_target': 'Room A',
                      'connection_generation': 1, 'joined_generation': 1, 'room_ready': True,
                      'members_cache': copy.deepcopy(self.data), 'admin_name': 'Admin',
                      'watchdog': True, 'last_url': 'loopback-test', 'call_timeout': 600}
        self.tree = FakeTree([self.member])
        self.tree.heading = Mock()
        self.root = Queue()
        self.sio = Mock()
        self.messages = Mock()
        self.messages.askyesno.return_value = True
        self.status = Mock()
        self.ns = {'state': self.state, 'root': self.root, 'sio': self.sio,
                   'member_tree': self.tree, 'messagebox': self.messages, 'set_status': self.status,
                   'shutdown_event': threading.Event(), 'status_info': {'people': {'old': {}}},
                   'addr_label': Mock(), 'room_info_label': Mock(), 'room_hint': Mock(),
                   'member_fit': Mock(), 'admin_name_entry': Mock(),
                   'new_room_entry': Mock(),
                   'show_lobby': Mock(), 'show_room': Mock(),
                   'updater': SimpleNamespace(APP_VERSION='test'),
                   'MY_IP': '127.0.0.1', 'PORT': 5010,
                   'C': {'red': 'red', 'amber': 'amber', 'green': 'green'},
                   'time': SimpleNamespace(monotonic=lambda: 50),
                   'STATUS_TH': {'wait': ('Waiting', 'muted'), 'pending': ('Pending', 'amber')},
                   '_status_cells': lambda name: (None, '', '', False, ''),
                   '_pending_label': lambda member: 'Pending', '_room_hint_text': lambda v: 'Hint'}
        exec(self.code, self.ns)

    def call(self, name, *args):
        return self.ns[name](*args)

    def fresh_room(self, sid='new-sid'):
        self.call('on_joined', {'room': 'Room A'})
        data = copy.deepcopy(self.data)
        data['members'][0]['sid'] = sid
        self.call('on_room_state', data)
        self.root.flush()

    def check_calls(self):
        return [c for c in self.sio.emit.call_args_list if c.args[0] == 'check_member']

    def test_disconnect_blocks_immediately_then_clears_rows_and_selection(self):
        self.call('disconnect')
        self.assertFalse(self.state['connected'])
        self.call('check_selected')
        self.assertFalse(self.check_calls())
        self.root.flush()
        self.assertEqual(self.tree.rows, {})
        self.assertEqual(self.tree.selection(), ())
        self.assertIsNone(self.state['members_cache'])

    def test_reconnect_requires_join_and_fresh_room_before_call(self):
        self.call('disconnect')
        self.call('connect')
        self.root.flush()
        self.call('check_selected')
        self.assertFalse(self.check_calls())
        self.call('on_joined', {'room': 'Room A'})
        self.root.flush()
        self.call('check_selected')
        self.assertFalse(self.check_calls())
        self.fresh_room()
        self.tree.selected = ['new-sid']
        self.call('check_selected')
        sent = self.check_calls()[0]
        self.assertEqual(sent.args[1], {'target_sid': 'new-sid', 'checker_name': 'Admin', 'room': 'Room A', 'ack': True})
        self.assertIn('callback', sent.kwargs)

    def test_queued_old_room_and_status_cannot_restore_stale_sid(self):
        self.call('on_room_state', copy.deepcopy(self.data))
        self.call('on_members_status', {'room': 'Room A', 'people': {'stale': {}}, 'current_round': 2})
        self.call('on_joined', {'room': 'Old room'})
        self.call('on_left', {})
        self.call('disconnect')
        self.call('connect')
        self.fresh_room()
        self.assertEqual(set(self.tree.rows), {'new-sid'})
        self.assertEqual(self.state['room'], 'Room A')
        self.assertNotIn('stale', self.ns['status_info']['people'])

    def test_wrong_room_packet_does_not_enable_actions(self):
        self.state.update(room_ready=False, joined_generation=None)
        bad = copy.deepcopy(self.data)
        bad['room'] = 'Other'
        self.call('on_room_state', bad)
        self.root.flush()
        self.assertFalse(self.state['room_ready'])

    def test_reversed_dispatch_buffers_room_and_status_until_join(self):
        self.call('disconnect')
        self.call('connect')
        self.root.flush()
        data = copy.deepcopy(self.data)
        data['members'][0]['sid'] = 'new-sid'
        self.call('on_members_status', {'room': 'Room A', 'current_round': 2, 'people': {'FICTIONAL': {'match': 'ok'}}})
        self.call('on_room_state', data)
        self.root.flush()
        self.assertFalse(self.state['room_ready'])
        self.assertEqual(self.tree.rows, {})
        self.call('on_joined', {'room': 'Room A'})
        self.root.flush()
        self.assertTrue(self.state['room_ready'])
        self.assertEqual(set(self.tree.rows), {'new-sid'})
        self.assertEqual(self.ns['status_info']['round'], 2)
        self.assertEqual(self.ns['status_info']['people'], {'FICTIONAL': {'match': 'ok'}})
        self.assertNotIn('pending_room_state', self.state)
        self.assertNotIn('pending_member_status', self.state)

    def test_early_buffers_from_disconnected_generation_are_not_reused(self):
        self.state['joined_generation'] = None
        self.state['room_ready'] = False
        self.call('on_room_state', copy.deepcopy(self.data))
        self.root.flush()
        self.assertIn('pending_room_state', self.state)
        self.call('disconnect')
        self.call('connect')
        self.root.flush()
        self.call('on_joined', {'room': 'Room A'})
        self.root.flush()
        self.assertFalse(self.state['room_ready'])
        self.assertEqual(self.tree.rows, {})

    def test_duplicate_join_ack_does_not_erase_ready_roster(self):
        self.call('on_joined', {'room': 'Room A'})
        self.root.flush()
        self.assertTrue(self.state['room_ready'])
        self.assertEqual(set(self.tree.rows), {'old-sid'})
        self.assertEqual(self.tree.selection(), ('old-sid',))

    def test_delayed_lower_revision_cannot_restore_removed_member_sid(self):
        newer = copy.deepcopy(self.data)
        newer.update(revision=20)
        newer['members'][0]['sid'] = 'new-sid'
        older = copy.deepcopy(self.data)
        older['revision'] = 19
        self.call('on_room_state', newer)
        self.call('on_room_state', older)
        self.root.flush()
        self.assertEqual(set(self.tree.rows), {'new-sid'})
        self.assertEqual(self.state['room_revisions']['Room A'], 20)
        self.assertEqual(self.tree.selection(), ())

    def test_revision_guard_preserves_newest_prejoin_buffer_and_drains_equal(self):
        self.state.update(joined_generation=None, room_ready=False)
        newer = copy.deepcopy(self.data)
        newer.update(revision=20)
        newer['members'][0]['sid'] = 'new-sid'
        older = copy.deepcopy(self.data)
        older['revision'] = 19
        self.call('on_room_state', newer)
        self.call('on_room_state', older)
        self.root.flush()
        self.call('on_joined', {'room': 'Room A'})
        self.root.flush()
        self.assertTrue(self.state['room_ready'])
        self.assertEqual(set(self.tree.rows), {'new-sid'})

    def test_revision_resets_on_reconnect_but_not_row_clear_and_legacy_is_supported(self):
        versioned = copy.deepcopy(self.data)
        versioned['revision'] = 500
        self.call('on_room_state', versioned)
        self.root.flush()
        self.call('_clear_member_rows')
        self.assertEqual(self.state['room_revisions']['Room A'], 500)
        self.call('disconnect')
        self.call('connect')
        self.root.flush()
        self.assertEqual(self.state['room_revisions'], {})
        restarted = copy.deepcopy(self.data)
        restarted['revision'] = 1
        self.call('on_joined', {'room': 'Room A'})
        self.call('on_room_state', restarted)
        self.root.flush()
        self.assertTrue(self.state['room_ready'])
        self.assertEqual(self.state['room_revisions']['Room A'], 1)
        self.call('on_room_state', copy.deepcopy(self.data))
        self.root.flush()
        self.assertEqual(set(self.tree.rows), {'old-sid'})

    def test_create_room_updates_expected_join_and_clears_old_selection(self):
        self.ns['new_room_entry'].get.return_value = 'New room'
        self.call('create_room')
        self.assertEqual(self.state['join_target'], 'New room')
        self.assertFalse(self.state['room_ready'])
        self.assertEqual(self.tree.selection(), ())
        self.call('on_joined', {'room': 'New room'})
        new = {'room': 'New room', 'members': [], 'admins': 1, 'call_timeout': 600}
        self.call('on_room_state', new)
        self.root.flush()
        self.assertEqual(self.state['room'], 'New room')
        self.assertTrue(self.state['room_ready'])

    def test_selection_absent_from_current_members_never_sends(self):
        self.tree.selected = ['removed-sid']
        self.call('check_selected')
        self.assertFalse(self.check_calls())

    def test_check_success_only_after_ack_and_timeout_never_retries(self):
        self.call('check_selected')
        self.assertNotIn('รับคำขอแล้ว', self.status.call_args.args[0])
        callback = self.check_calls()[0].kwargs['callback']
        self.root.flush(8000)
        self.assertEqual(len(self.check_calls()), 1)
        callback({'ok': True})
        self.root.flush()
        self.assertIn('รับคำขอแล้ว', self.status.call_args.args[0])
        self.assertEqual(len(self.check_calls()), 1)

    def test_rejected_or_old_server_ack_never_claims_success_or_retries(self):
        for result in ({'ok': False, 'msg': 'stale'}, None):
            with self.subTest(result=result):
                self.sio.reset_mock()
                self.call('check_selected')
                self.check_calls()[0].kwargs['callback'](result)
                self.root.flush()
                self.root.flush(8000)
                self.assertEqual(len(self.check_calls()), 1)
                self.assertNotIn('รับคำขอแล้ว', self.status.call_args.args[0])

    def test_late_ack_after_reconnect_does_not_update_current_room(self):
        self.call('check_selected')
        callback = self.check_calls()[0].kwargs['callback']
        self.call('disconnect')
        self.call('connect')
        self.fresh_room()
        self.status.reset_mock()
        callback({'ok': True})
        self.root.flush()
        self.status.assert_not_called()

    def pending(self):
        self.state['members_cache']['members'][0].update(status='pending', call=123)

    def test_cancel_includes_room_and_original_call(self):
        self.pending()
        self.call('cancel_selected')
        self.assertEqual(self.sio.emit.call_args.args, ('cancel_check',
                         {'target_sid': 'old-sid', 'checker_name': 'Admin', 'call': 123, 'room': 'Room A'}))

    def test_cancel_dialog_disconnect_or_room_change_never_sends(self):
        self.pending()
        def reconnect(*args):
            self.call('disconnect')
            self.call('connect')
            self.fresh_room()
            return True
        self.messages.askyesno.side_effect = reconnect
        self.call('cancel_selected')
        self.assertFalse(any(c.args[0] == 'cancel_check' for c in self.sio.emit.call_args_list))


if __name__ == '__main__':
    unittest.main()
