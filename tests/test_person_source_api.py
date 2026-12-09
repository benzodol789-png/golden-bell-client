"""A registered draft is not active until a scoped grant receives a valid ACK."""
import ast
import copy
import json
from pathlib import Path
import queue
import tempfile
import threading
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from admin_groups_preview import DepartmentManager
from admin_groups_store import PreviewStore
from person_source_api import PersonSourceAPI, PersonSourceError, clean_bell_reply, group_ids
from telegram_admin_broker import BrokerClient, BrokerError


ACCOUNT = 'broker-' + 'a' * 32
TOKEN = 'b' * 43
GRANT = 'c' * 43
TARGET = {'name': 'TEST-ALPHA-SITE', 'identity': 'sid-current', 'room': 'Fixture room'}
GROUPS = {'attendance': {'id': '-1001111111111', 'title': 'OL temporary', 'account_id': 'account1'},
          'activity': {'id': '-1002222222222', 'title': 'LKA', 'account_id': 'account2'}}
UID = '1234567890'


def inspection():
    return {'groups': {key: {field: value[field] for field in ('id', 'title')} for key, value in GROUPS.items()},
            'candidates': [{'user_id': UID, 'username': 'TEST-ALPHA-SITE (08.00-20.00)',
                            'evidence': [{'purpose': 'activity', 'chat_id': GROUPS['activity']['id'],
                                          'message_id': 12, 'at': '2026-12-09T04:08:48+00:00'}]}]}


def active():
    return {'ok': True, 'revision': 'rev-1', 'binding': {
        'key': 'test-alpha-site', 'name': TARGET['name'], 'revision': 'rev-1',
        'telegram_user_id': UID, 'source_username': 'TEST-ALPHA-SITE (08.00-20.00)',
        'groups': inspection()['groups']}}


class PersonSourceTests(unittest.TestCase):
    def setUp(self):
        self.broker = Mock()
        self.broker.inspect_person.return_value = inspection()
        self.broker.binding_grant.return_value = {'grant_id': 'd' * 32, 'grant_token': GRANT,
                                                  'expires_at': '2026-12-09T04:20:00+00:00'}
        self.reply, self.calls = active(), []
        def bell(event, payload):
            self.calls.append((event, copy.deepcopy(payload)))
            return copy.deepcopy(self.reply)
        self.account_loader = Mock(return_value={'account_id': ACCOUNT, 'account_token': TOKEN})
        self.api = PersonSourceAPI(bell, self.account_loader, lambda: self.broker)
        self.current = Mock(return_value=True)

    def verified(self):
        return self.api.inspect(TARGET, GROUPS, self.current)

    def apply(self, verified=None, user_id=UID, current=None):
        return self.api.apply(TARGET, GROUPS, verified or self.verified(), user_id, None, current or self.current)

    def test_cross_department_pair_reverified_under_current_account_and_scope_only_sent_to_bell(self):
        before = copy.deepcopy(GROUPS)
        checked = self.verified()
        self.assertEqual(checked['account_id'], ACCOUNT)
        self.assertTrue(all(group['account_id'] == ACCOUNT for group in checked['groups'].values()))
        self.assertEqual(self.apply(checked), clean_bell_reply(active(), TARGET['name']))
        self.assertEqual(self.broker.inspect_person.call_count, 2)
        self.broker.inspect_person.assert_called_with(TOKEN, TARGET['name'], group_ids(GROUPS))
        self.broker.binding_grant.assert_called_once_with(TOKEN, TARGET['name'], group_ids(GROUPS), UID)
        event, sent = self.calls[0]
        self.assertEqual(event, 'person_source_apply')
        self.assertEqual(sent, {'sid': TARGET['identity'], 'name': TARGET['name'], 'room': TARGET['room'],
                                'grant_id': 'd' * 32, 'grant_token': GRANT, 'expected_revision': None})
        self.assertNotIn(TOKEN, json.dumps(self.calls))
        self.assertEqual(GROUPS, before)

    def test_no_auth_or_invalid_protected_record_never_requests_groups(self):
        for account in (None, {}, {'account_id': ACCOUNT}, {'account_id': 'account1', 'account_token': TOKEN}):
            with self.subTest(account=bool(account)):
                self.account_loader.return_value = account
                with self.assertRaisesRegex(PersonSourceError, 'QR'):
                    self.verified()
        self.broker.inspect_person.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_group_access_failure_is_safe_and_no_activation(self):
        self.broker.inspect_person.side_effect = BrokerError('group_unavailable')
        with self.assertRaises(PersonSourceError) as error:
            self.verified()
        self.assertEqual(error.exception.code, 'group_unavailable')
        self.assertEqual(self.calls, [])
        self.broker.close.assert_called_once()

    def test_account_change_after_inspect_requires_fresh_inspection(self):
        checked = self.verified()
        self.account_loader.return_value = {'account_id': 'broker-' + 'z' * 32, 'account_token': TOKEN}
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked)
        self.assertEqual(error.exception.code, 'login_required')
        self.broker.binding_grant.assert_not_called()

    def test_changed_group_or_unselected_uid_cannot_be_granted(self):
        checked = self.verified()
        for selected in ('', '111111', UID):
            with self.subTest(selected=selected):
                changed = copy.deepcopy(checked)
                if selected == UID:
                    changed['groups']['activity']['id'] = '-1009999'
                with self.assertRaises(PersonSourceError):
                    self.apply(changed, selected)
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_apply_cannot_pick_another_verified_candidate_with_a_different_name(self):
        checked = self.verified()
        checked['candidates'].append(dict(copy.deepcopy(checked['candidates'][0]), user_id='222', username='TEST-BETA-SITE'))
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked, '222')
        self.assertEqual(error.exception.code, 'unverified')
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_apply_recomputes_identity_if_candidate_list_changes_after_inspection(self):
        checked = self.verified()
        checked['candidates'][0]['user_id'] = '222'
        with self.assertRaises(PersonSourceError):
            self.apply(checked)
        self.broker.binding_grant.assert_not_called()

    def test_apply_rejects_ambiguous_or_missing_name_before_requesting_grant(self):
        for ambiguous in (False, True):
            checked = self.verified()
            if ambiguous:
                checked['candidates'].append(dict(copy.deepcopy(checked['candidates'][0]), user_id='222'))
            else:
                checked['candidates'][0]['username'] = 'TEST-BETA-SITE'
            with self.subTest(ambiguous=ambiguous), self.assertRaises(PersonSourceError) as error:
                self.apply(checked)
            self.assertEqual(error.exception.code, 'person_ambiguous' if ambiguous else 'person_not_found')
        self.broker.binding_grant.assert_not_called()

    def test_second_matching_uid_appearing_after_verify_stops_save_before_grant(self):
        checked = self.verified()
        fresh = inspection()
        fresh['candidates'].append(dict(copy.deepcopy(fresh['candidates'][0]), user_id='222'))
        self.broker.inspect_person.return_value = fresh
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked)
        self.assertEqual(error.exception.code, 'person_ambiguous')
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_fresh_unique_identity_cannot_replace_the_uid_shown_after_verify(self):
        checked = self.verified()
        fresh = inspection()
        fresh['candidates'][0]['user_id'] = '222'
        self.broker.inspect_person.return_value = fresh
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked)
        self.assertEqual(error.exception.code, 'unverified')
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_immediate_save_read_limit_retries_read_once_without_retrying_mutation(self):
        checked = self.verified()
        self.broker.inspect_person.side_effect = [BrokerError('rate_limited'), inspection()]
        with patch('person_source_api.time.sleep') as sleep:
            result = self.apply(checked)
        sleep.assert_called_once_with(2.1)
        self.assertEqual(result['binding']['telegram_user_id'], UID)
        self.broker.binding_grant.assert_called_once()
        self.assertEqual(len(self.calls), 1)

    def test_stale_sid_prevents_read_inspect_and_apply_requests(self):
        checked = self.verified()
        self.current.return_value = False
        for operation in (lambda: self.api.get(TARGET, self.current), self.verified, lambda: self.apply(checked)):
            with self.subTest(operation=operation), self.assertRaises(PersonSourceError) as error:
                operation()
            self.assertEqual(error.exception.code, 'stale_target')
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_disconnect_during_grant_does_not_send_mutation(self):
        checked = self.verified()
        current = Mock(side_effect=[True, True, False])
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked, current=current)
        self.assertEqual(error.exception.code, 'stale_target')
        self.broker.binding_grant.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_disconnect_during_fresh_inspect_prevents_grant(self):
        checked = self.verified()
        current = Mock(side_effect=[True, False])
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked, current=current)
        self.assertEqual(error.exception.code, 'stale_target')
        self.broker.binding_grant.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_disconnect_during_ack_does_not_claim_success(self):
        checked = self.verified()
        current = Mock(side_effect=[True, True, True, False])
        with self.assertRaises(PersonSourceError) as error:
            self.apply(checked, current=current)
        self.assertEqual(error.exception.code, 'stale_target')
        self.assertEqual(len(self.calls), 1)

    def test_failed_or_wrong_person_ack_never_returns_active_binding(self):
        checked = self.verified()
        bad_uid, bad_group, bad_name = active(), active(), active()
        bad_uid['binding']['telegram_user_id'] = '111'
        bad_group['binding']['groups']['activity']['id'] = '-100111'
        bad_name['binding']['name'] = 'Another employee'
        for reply in ({'ok': False, 'error': 'revision_conflict', 'message': TOKEN}, {'ok': True},
                      {'ok': True, 'binding': None, 'revision': None}, bad_uid, bad_group, bad_name):
            self.reply = reply
            with self.subTest(reply=list(reply)), self.assertRaises(PersonSourceError) as error:
                self.apply(checked)
            self.assertNotIn(TOKEN, str(error.exception))

    def test_reply_metadata_drops_secrets_and_checks_revision(self):
        reply = active()
        reply['binding'].update(account_token=TOKEN, grant_token=GRANT)
        clean = clean_bell_reply(reply, TARGET['name'])
        self.assertNotIn(TOKEN, json.dumps(clean))
        self.assertNotIn(GRANT, json.dumps(clean))
        reply['binding']['revision'] = 'other'
        with self.assertRaises(PersonSourceError):
            clean_bell_reply(reply, TARGET['name'])

    def test_inspection_cannot_inject_a_group_or_identity_without_evidence(self):
        wrong_group = inspection()
        wrong_group['groups']['activity']['id'] = '-100111'
        no_evidence = inspection()
        no_evidence['candidates'][0]['evidence'] = []
        foreign_evidence = inspection()
        foreign_evidence['candidates'][0]['evidence'][0]['chat_id'] = '-100111'
        for value in (wrong_group, no_evidence, foreign_evidence):
            self.broker.inspect_person.return_value = value
            with self.subTest(value=value), self.assertRaises(PersonSourceError):
                self.verified()

    def test_clear_is_explicit_cas_and_has_no_account_secret(self):
        self.reply = {'ok': True, 'binding': None, 'revision': None}
        self.assertEqual(self.api.clear(TARGET, 'rev-1', self.current), {'binding': None, 'revision': None})
        self.assertEqual(self.calls, [('person_source_clear', {'sid': TARGET['identity'], 'name': TARGET['name'],
                                     'room': TARGET['room'], 'expected_revision': 'rev-1'})])
        self.account_loader.assert_not_called()
        self.broker.binding_grant.assert_not_called()

    def test_activation_does_not_rewrite_registry_drafts_other_people_or_secrets(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            store = PreviewStore(base / 'draft.json', base / 'catalog.json')
            store.assign_person('Other employee', 'ONLINE', {'attendance': None, 'activity': None})
            store.data['groups'] = [dict(GROUPS['attendance'], department='ONLINE ชั่วคราว', purpose='attendance'),
                                    dict(GROUPS['activity'], department='88OK', purpose='activity')]
            store.save()
            before = store.path.read_bytes()
            self.apply()
            self.assertEqual(store.path.read_bytes(), before)
            self.assertEqual(len(store.data['assignments']), 1)
            self.assertEqual([g['department'] for g in store.data['groups']], ['ONLINE ชั่วคราว', '88OK'])
            for path in base.iterdir():
                self.assertNotIn(TOKEN.encode(), path.read_bytes())
                self.assertNotIn(GRANT.encode(), path.read_bytes())


class Value:
    def __init__(self, value=''):
        self.value = value
    def set(self, value):
        self.value = value
    def get(self):
        return self.value


def editor():
    window = SimpleNamespace(_closed=threading.Event(), _can_save=lambda: True,
                             _source_api=Mock(), _runtime_loaded=True, _runtime_binding=None,
                             _revision=None, _inspection=None, _resolved_person=None, _busy=False, _phase=None,
                             _confirmed_purposes=set(), _explicit_edit=False, _auto_timer=None, _auto_waiting=False,
                             _generation=0, _results=queue.Queue(), _target=copy.deepcopy(TARGET),
                             selected_name=TARGET['name'], groups=copy.deepcopy(GROUPS),
                             _dirty=set(), _edit_buttons=[Mock()], match_status=Value(), match_label=Mock(),
                             active_status=Value('original'), feedback=Value(),
                             reload_button=Mock(), original_button=Mock(), retry_button=Mock(),
                             _refresh_groups=Mock(), _capture_form=Mock(), after=Mock(), after_cancel=Mock())
    for name in ('_target_current', '_clear_inspection', '_refresh_controls',
                 '_start_operation', '_poll_results', '_load_active', '_accept_active', '_verify_groups',
                 '_accept_inspection', '_activate_person', '_return_original', '_choices_ready', '_schedule_auto',
                 '_auto_start', '_retry_auto', '_set_group', '_clear_group', '_changed', '_on_destroy'):
        setattr(window, name, MethodType(getattr(DepartmentManager, name), window))
    window._source_api.get.return_value = {'binding': None, 'revision': None}
    def inspect(target, groups, current):
        result = inspection()
        result['groups'] = copy.deepcopy(groups)
        return result
    def apply(target, groups, inspected, user_id, revision, current):
        result = active()
        result['binding']['groups'] = copy.deepcopy(groups)
        return clean_bell_reply(result, target['name'])
    window._source_api.inspect.side_effect = inspect
    window._source_api.apply.side_effect = apply
    window._source_api.clear.return_value = {'binding': None, 'revision': None}
    return window


class PersonSourceEditorTests(unittest.TestCase):
    @staticmethod
    def settle(window):
        while window._busy:
            result = window._results.get(timeout=3)
            window._results.put(result)
            window._poll_results()

    @staticmethod
    def choose_pair(window):
        window._set_group('attendance', GROUPS['attendance'])
        window._set_group('activity', GROUPS['activity'])

    def test_get_on_open_does_not_apply_saved_draft_or_request_grant(self):
        window = editor()
        window._source_api.get.return_value = {'binding': None, 'revision': None}
        window._load_active()
        self.settle(window)
        self.assertIsNone(window._runtime_binding)
        self.assertEqual(window.groups, GROUPS)
        window._source_api.apply.assert_not_called()
        window._source_api.inspect.assert_not_called()
        self.assertFalse(window._choices_ready())

    def test_fresh_pair_automatically_inspects_resolves_applies_and_waits_for_ack(self):
        window = editor()
        self.choose_pair(window)
        self.assertIsNotNone(window._auto_timer)
        window._source_api.inspect.assert_not_called()
        window._auto_start()
        self.settle(window)
        window._source_api.inspect.assert_called_once()
        window._source_api.apply.assert_called_once()
        self.assertEqual(window._source_api.apply.call_args.args[3], UID)
        self.assertEqual(window._runtime_binding['telegram_user_id'], UID)
        self.assertNotIn(UID, window.match_status.get())
        self.assertFalse(window._explicit_edit)

    def test_old_draft_second_group_is_not_silently_approved_by_first_selection(self):
        window = editor()
        window._set_group('attendance', GROUPS['attendance'])
        window._auto_start()
        self.assertIsNone(window._auto_timer)
        window._source_api.inspect.assert_not_called()
        window._source_api.apply.assert_not_called()
        self.assertEqual(window._confirmed_purposes, {'attendance'})

    def test_activity_only_requires_explicit_attendance_opt_out(self):
        window = editor()
        window._set_group('activity', GROUPS['activity'])
        window._auto_start()
        window._source_api.apply.assert_not_called()
        window._clear_group('attendance')
        window._auto_start()
        self.settle(window)
        self.assertIsNone(window._source_api.apply.call_args.args[1]['attendance'])
        self.assertIsNone(window._runtime_binding['groups']['attendance'])

    def test_existing_active_config_or_registry_refresh_never_reapplies_on_open(self):
        window = editor()
        window._accept_active(clean_bell_reply(active(), TARGET['name']))
        window._auto_start()
        window._source_api.inspect.assert_not_called()
        window._source_api.apply.assert_not_called()
        self.assertIsNone(window._auto_timer)

    def test_ambiguous_or_missing_name_keeps_binding_and_exposes_manual_retry(self):
        for ambiguous in (False, True):
            window, result = editor(), inspection()
            window._runtime_binding = active()['binding']
            self.choose_pair(window)
            if ambiguous:
                result['candidates'].append(dict(copy.deepcopy(result['candidates'][0]), user_id='222'))
            else:
                result['candidates'][0]['username'] = 'TEST-BETA-SITE'
            window._source_api.inspect.side_effect = None
            window._source_api.inspect.return_value = result
            window._auto_start()
            self.settle(window)
            self.assertIsNone(window._resolved_person)
            self.assertIsNone(window._inspection)
            window.retry_button.configure.assert_called_with(state='normal')
            self.assertIn('หลายบัญชี' if ambiguous else 'ยังไม่พบชื่อ', window.match_status.get())
            window._activate_person()
            window._source_api.apply.assert_not_called()
            self.assertEqual(window._runtime_binding, active()['binding'])

    def test_edit_during_inspection_discards_old_result_and_requeues_current_pair(self):
        window = editor()
        self.choose_pair(window)
        old_generation = window._generation
        window._busy, window._phase = True, 'inspect'
        revised = dict(GROUPS['activity'], id='-1003333333333')
        self.assertTrue(window._set_group('activity', revised))
        window._results.put((old_generation, window._accept_inspection, inspection(), None, False, 'inspect'))
        window._poll_results()
        window._source_api.apply.assert_not_called()
        window._auto_start()
        self.settle(window)
        self.assertEqual(window._source_api.apply.call_args.args[1]['activity'], revised)

    def test_apply_freezes_group_edits_and_duplicate_triggers(self):
        window = editor()
        self.choose_pair(window)
        window._busy, window._phase = True, 'apply'
        prior = copy.deepcopy(window.groups)
        self.assertFalse(window._set_group('activity', None))
        window._retry_auto()
        window._auto_start()
        self.assertEqual(window.groups, prior)
        window._source_api.apply.assert_not_called()

    def test_clearing_both_sources_does_not_auto_clear_existing_binding(self):
        window = editor()
        window._accept_active(clean_bell_reply(active(), TARGET['name']))
        window._clear_group('attendance')
        window._clear_group('activity')
        window._auto_start()
        window._source_api.apply.assert_not_called()
        window._source_api.clear.assert_not_called()
        self.assertEqual(window._runtime_binding, active()['binding'])

    def test_close_cancels_debounce_before_any_network(self):
        window = editor()
        self.choose_pair(window)
        window._on_destroy(SimpleNamespace(widget=window))
        window._auto_start()
        window.after_cancel.assert_called()
        window._source_api.inspect.assert_not_called()

    def test_failed_ack_clears_verified_identity_without_claiming_active(self):
        window = editor()
        window._inspection = inspection()
        callback = Mock()
        window._results.put((0, callback, None, PersonSourceError('revision_conflict'), True, 'apply'))
        window._poll_results()
        callback.assert_not_called()
        self.assertIsNone(window._runtime_binding)
        self.assertIsNone(window._inspection)
        self.assertFalse(window._runtime_loaded)
        self.assertIn('โหลดใหม่', window.active_status.get())

    def test_membership_error_clears_candidate_and_preserves_existing_binding(self):
        window = editor()
        window._runtime_binding = active()['binding']
        window._inspection = inspection()
        window._results.put((0, Mock(), None, PersonSourceError('group_unavailable'), False, 'inspect'))
        window._poll_results()
        self.assertEqual(window._runtime_binding, active()['binding'])
        self.assertIsNone(window._inspection)

    def test_stale_target_after_network_cannot_display_success(self):
        window = editor()
        window._can_save = lambda: False
        callback = Mock()
        window._results.put((0, callback, clean_bell_reply(active(), TARGET['name']), None, True, 'apply'))
        window._poll_results()
        callback.assert_not_called()
        self.assertIsNone(window._runtime_binding)

    def test_verified_server_ack_updates_only_ui_metadata(self):
        window = editor()
        window._results.put((0, window._accept_active, clean_bell_reply(active(), TARGET['name']), None, True, 'load'))
        window._poll_results()
        self.assertEqual(window._runtime_binding, active()['binding'])
        self.assertEqual(window._revision, 'rev-1')
        self.assertIn(active()['binding']['source_username'], window.active_status.get())
        self.assertNotIn(UID, window.active_status.get())
        self.assertNotIn(TOKEN, repr(vars(window)))

    def test_cancel_return_original_has_no_server_mutation(self):
        window = editor()
        window._runtime_binding = active()['binding']
        with patch('admin_groups_preview.messagebox.askyesno', return_value=False):
            window._return_original()
        window._source_api.clear.assert_not_called()


class ScopedGrantTransportTests(unittest.TestCase):
    def test_inspection_and_grants_only_use_account_authenticated_fixed_routes(self):
        broker = BrokerClient()
        self.addCleanup(broker.close)
        broker._request = Mock(return_value=inspection())
        broker.inspect_person(TOKEN, TARGET['name'], group_ids(GROUPS))
        broker._request.assert_called_once_with('POST', '/v1/account/inspect-person', token=TOKEN,
            body={'employee_name': TARGET['name'], 'groups': group_ids(GROUPS)}, person=True)
        response = {'grant_id': 'd' * 32, 'grant_token': GRANT, 'expires_at': '2026-12-09T04:20:00+00:00',
                    'account_token': TOKEN}
        broker._request = Mock(return_value=response)
        result = broker.binding_grant(TOKEN, TARGET['name'], group_ids(GROUPS), UID)
        self.assertEqual(set(result), {'grant_id', 'grant_token', 'expires_at'})
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertEqual(broker._request.call_args.args, ('POST', '/v1/account/binding-grants'))

    def test_bounded_history_request_allows_broker_read_budget_with_no_global_timeout_change(self):
        with patch('telegram_admin_broker.requests.Session') as factory:
            session = factory.return_value
            response = Mock(status_code=200, url='https://golden-bell-telegram-admin-production.up.railway.app/v1/account/inspect-person')
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.iter_content.return_value = [json.dumps(inspection()).encode()]
            session.request.return_value = response
            broker = BrokerClient()
            broker.inspect_person(TOKEN, TARGET['name'], group_ids(GROUPS))
            self.assertEqual(session.request.call_args.kwargs['timeout'], (5, 120))
            self.assertFalse(session.request.call_args.kwargs['allow_redirects'])


class AdminSourceRoundTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'admin.py'
        tree = ast.parse(path.read_text('utf-8-sig'))
        methods = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name in ('_rounds_cell', '_status_cells')]
        self.state = {'round': 3, 'people': {}}
        self.scope = {'status_info': self.state, '_dots_image': lambda rounds: rounds,
                      '_activity_text': lambda _: 'activity', '_today_text': lambda _: 'today'}
        exec(compile(ast.Module(body=methods, type_ignores=[]), str(path), 'exec'), self.scope)

    def test_bound_person_uses_selected_group_round_and_original_person_keeps_global_round(self):
        info = {'rounds': ['green', 'gray', 'gray'], 'times': ['09:00', '13:00', '18:00'],
                'status_source': 'admin_telegram', 'current_round': 1}
        self.assertEqual(self.scope['_rounds_cell'](info)[1], '  09:00')
        info['status_source'] = 'legacy_readonly'
        self.assertEqual(self.scope['_rounds_cell'](info)[1], '  18:00')

    def test_unavailable_bound_source_is_not_reported_as_unknown_employee(self):
        self.state['people']['ALPHA'] = {'status_source': 'admin_telegram', 'match': 'source_unavailable'}
        result = self.scope['_status_cells']('ALPHA')
        self.assertIn('อ่านกลุ่ม', result[2])
        self.assertNotIn('ไม่พบในระบบ', result[2])


if __name__ == '__main__':
    unittest.main()
