"""Explicit per-person sources: scoped broker grants, then Bell acknowledgment.

No credentials or grants are written to disk. A group catalog is not permission
to read it: the broker rechecks selected groups under the signed-in account.
"""
from datetime import datetime
import re
import threading
import time

from telegram_admin_broker import BrokerClient, BrokerError, valid_account_id, valid_token
from telegram_admin_broker_credentials import load_broker_account
from person_name_match import NameMatchError, resolve_person

PURPOSES = ('attendance', 'activity')
_bell_lock = threading.Lock()
MESSAGES = {
    'stale_target': 'รายชื่อหรือการเชื่อมต่อเปลี่ยนแล้ว กรุณาเลือกพนักงานอีกครั้ง',
    'login_required': 'กรุณาสแกน QR เข้าบัญชี Telegram ที่เข้าถึงทั้งสองกลุ่มก่อน',
    'group_unavailable': 'บัญชี Telegram ปัจจุบันเข้าถึงกลุ่มที่เลือกไม่ได้ กรุณาตรวจกลุ่มหรือเปลี่ยนบัญชี',
    'evidence_missing': 'ยังไม่พบหลักฐานของพนักงานคนนี้ในกลุ่มที่เลือก กรุณาโหลดตรวจอีกครั้ง',
    'session_invalid': 'บัญชี Telegram หมดอายุ กรุณาสแกน QR เชื่อมต่อใหม่',
    'invalid_token': 'บัญชี Telegram หมดอายุ กรุณาสแกน QR เชื่อมต่อใหม่',
    'rate_limited': 'กำลังตรวจข้อมูลหลายรายการ กรุณารอสักครู่แล้วลองใหม่',
    'service_busy': 'ระบบกำลังตรวจข้อมูลรายการอื่น กรุณารอสักครู่แล้วลองใหม่',
    'client_update_required': 'กรุณาอัปเดตโปรแกรมพนักงานคนนี้เป็นรุ่นใหม่ก่อนเปิดใช้กลุ่มที่เลือก',
    'revision_conflict': 'การตั้งค่าถูกเปลี่ยนจากอีกหน้าต่างแล้ว กรุณาโหลดการตั้งค่าปัจจุบันใหม่',
    'unverified': 'กรุณาตรวจกลุ่มและค้นหาพนักงานก่อนเปิดใช้งาน',
    'person_not_found': 'ยังไม่พบชื่อพนักงานคนนี้ในกลุ่มที่เลือก กรุณาตรวจชื่อและกลุ่ม แล้วค้นหาอีกครั้ง',
    'person_ambiguous': 'พบชื่อพนักงานตรงกันหลายบัญชี กรุณาใช้ชื่อเต็มให้ตรงกับในกลุ่ม แล้วค้นหาอีกครั้ง',
    'invalid_request': 'ข้อมูลกลุ่มหรือตัวตนไม่ครบ กรุณาเลือกใหม่',
    'invalid_response': 'ข้อมูลตอบกลับไม่ครบ ยังไม่ยืนยันการเปลี่ยนแหล่งข้อมูล กรุณาโหลดใหม่',
    'unavailable': 'เชื่อมต่อไม่สำเร็จ ยังไม่ยืนยันการเปลี่ยนแหล่งข้อมูล กรุณาโหลดใหม่',
}


class PersonSourceError(Exception):
    def __init__(self, code='unavailable'):
        self.code = code if code in MESSAGES else 'unavailable'
        super().__init__(MESSAGES[self.code])


def resolved_person(name, inspection):
    try:
        return resolve_person(name, inspection.get('candidates') if isinstance(inspection, dict) else None)
    except NameMatchError as error:
        raise PersonSourceError(error.code) from None


def _text(value, maximum=256):
    return isinstance(value, str) and 0 < len(value) <= maximum and all(ch.isprintable() for ch in value)


def _uid(value):
    return isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,19}', value) is not None


def _chat(value):
    return isinstance(value, str) and re.fullmatch(r'-[1-9][0-9]{0,23}', value) is not None


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) and len(value) <= 80 else None
        return parsed is not None and parsed.tzinfo is not None and parsed.utcoffset() is not None
    except ValueError:
        return False


def group_ids(groups):
    if not isinstance(groups, dict):
        raise PersonSourceError('invalid_request')
    result = {}
    for purpose in PURPOSES:
        value = groups.get(purpose)
        if value is None:
            result[purpose] = None
        elif isinstance(value, dict) and _chat(value.get('id')):
            result[purpose] = value['id']
        else:
            raise PersonSourceError('invalid_request')
    if not any(result.values()):
        raise PersonSourceError('invalid_request')
    return result


def clean_inspection(value, selected, account_id):
    if not isinstance(value, dict) or not valid_account_id(account_id):
        raise PersonSourceError('invalid_response')
    raw_groups, candidates = value.get('groups'), value.get('candidates')
    if not isinstance(raw_groups, dict) or not isinstance(candidates, list) or len(candidates) > 200:
        raise PersonSourceError('invalid_response')
    groups = {}
    for purpose in PURPOSES:
        group = raw_groups.get(purpose)
        if selected[purpose] is None:
            if group is not None:
                raise PersonSourceError('invalid_response')
            groups[purpose] = None
        elif not isinstance(group, dict) or group.get('id') != selected[purpose] or not _text(group.get('title')):
            raise PersonSourceError('invalid_response')
        else:
            groups[purpose] = {'id': group['id'], 'title': group['title'], 'account_id': account_id}
    clean, seen = [], set()
    for person in candidates:
        if (not isinstance(person, dict) or not _uid(person.get('user_id'))
                or not _text(person.get('username')) or person['user_id'] in seen):
            raise PersonSourceError('invalid_response')
        evidence = person.get('evidence')
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 4:
            raise PersonSourceError('invalid_response')
        safe = []
        for item in evidence:
            if (not isinstance(item, dict) or item.get('purpose') not in PURPOSES
                    or item.get('chat_id') != selected[item['purpose']]
                    or selected[item['purpose']] is None
                    or type(item.get('message_id')) is not int or item['message_id'] <= 0
                    or not _stamp(item.get('at'))):
                raise PersonSourceError('invalid_response')
            safe.append({key: item[key] for key in ('purpose', 'chat_id', 'message_id', 'at')})
        clean.append({'user_id': person['user_id'], 'username': person['username'], 'evidence': safe})
        seen.add(person['user_id'])
    return {'groups': groups, 'candidates': clean, 'account_id': account_id}


def clean_bell_reply(value, name):
    if not isinstance(value, dict) or value.get('ok') is not True:
        code = value.get('error') if isinstance(value, dict) else 'unavailable'
        raise PersonSourceError(code)
    if 'binding' not in value or 'revision' not in value:
        raise PersonSourceError('invalid_response')
    revision, binding = value.get('revision'), value.get('binding')
    if binding is None:
        if revision is not None:
            raise PersonSourceError('invalid_response')
        return {'binding': None, 'revision': None}
    if (not isinstance(binding, dict) or not _text(revision, 128) or binding.get('revision') != revision
            or binding.get('name') != name or not _text(binding.get('key'), 256)
            or not _uid(binding.get('telegram_user_id')) or not _text(binding.get('source_username'))
            or not isinstance(binding.get('groups'), dict)):
        raise PersonSourceError('invalid_response')
    groups = {}
    for purpose in PURPOSES:
        group = binding['groups'].get(purpose)
        if group is None:
            groups[purpose] = None
        elif isinstance(group, dict) and _chat(group.get('id')) and _text(group.get('title')):
            groups[purpose] = {key: group[key] for key in ('id', 'title')}
        else:
            raise PersonSourceError('invalid_response')
    if not any(groups.values()):
        raise PersonSourceError('invalid_response')
    result = {key: binding[key] for key in ('name', 'key', 'revision', 'telegram_user_id', 'source_username')}
    result['groups'] = groups
    return {'binding': result, 'revision': revision}


class PersonSourceAPI:
    def __init__(self, bell_call, account_loader=load_broker_account, broker_factory=BrokerClient):
        self.bell_call = bell_call
        self.account_loader = account_loader
        self.broker_factory = broker_factory

    @staticmethod
    def _guard(target, current):
        try:
            is_current = callable(current) and bool(current())
        except Exception:
            is_current = False
        if (not isinstance(target, dict) or not all(_text(target.get(key)) for key in ('identity', 'name', 'room'))
                or not is_current):
            raise PersonSourceError('stale_target')
        return {'sid': target['identity'], 'name': target['name'], 'room': target['room']}

    def _bell(self, event, payload):
        try:
            with _bell_lock:
                return self.bell_call(event, payload)
        except Exception:
            raise PersonSourceError('unavailable') from None

    def _account(self):
        try:
            account = self.account_loader()
        except Exception:
            raise PersonSourceError('login_required') from None
        if (not isinstance(account, dict) or not valid_account_id(account.get('account_id'))
                or not valid_token(account.get('account_token'))):
            raise PersonSourceError('login_required')
        return {key: account[key] for key in ('account_id', 'account_token')}

    @staticmethod
    def _revision(value):
        if value is not None and not _text(value, 128):
            raise PersonSourceError('invalid_request')
        return value

    def get(self, target, current):
        payload = self._guard(target, current)
        reply = self._bell('person_source_get', payload)
        self._guard(target, current)
        return clean_bell_reply(reply, payload['name'])

    def inspect(self, target, groups, current):
        payload = self._guard(target, current)
        selected = group_ids(groups)
        account = self._account()
        broker = self.broker_factory()
        try:
            response = broker.inspect_person(account['account_token'], payload['name'], selected)
            self._guard(target, current)
            return clean_inspection(response, selected, account['account_id'])
        except BrokerError as error:
            raise PersonSourceError(error.code) from None
        finally:
            broker.close()

    def apply(self, target, groups, inspection, user_id, expected_revision, current):
        payload = self._guard(target, current)
        expected_revision = self._revision(expected_revision)
        selected = group_ids(groups)
        if (not isinstance(inspection, dict) or group_ids(inspection.get('groups')) != selected
                or not _uid(user_id)):
            raise PersonSourceError('unverified')
        candidate = resolved_person(payload['name'], inspection)
        if candidate['user_id'] != user_id:
            raise PersonSourceError('unverified')
        account = self._account()
        if account['account_id'] != inspection.get('account_id'):
            raise PersonSourceError('login_required')
        broker = self.broker_factory()
        try:
            # Names can change, or a second matching UID can appear while the
            # admin reviews the form. Re-read before creating the scoped grant.
            try:
                response = broker.inspect_person(account['account_token'], payload['name'], selected)
            except BrokerError as error:
                if error.code != 'rate_limited':
                    raise
                # Verify followed immediately by Save can hit the broker's
                # two-second read limit. Retry this read once, off the UI thread.
                time.sleep(2.1)
                self._guard(target, current)
                response = broker.inspect_person(account['account_token'], payload['name'], selected)
            self._guard(target, current)
            fresh = clean_inspection(response, selected, account['account_id'])
            if resolved_person(payload['name'], fresh)['user_id'] != user_id:
                raise PersonSourceError('unverified')
            grant = broker.binding_grant(account['account_token'], payload['name'], selected, user_id)
            self._guard(target, current)
            payload.update(grant_id=grant['grant_id'], grant_token=grant['grant_token'], expected_revision=expected_revision)
            reply = self._bell('person_source_apply', payload)
            self._guard(target, current)
            cleaned = clean_bell_reply(reply, target['name'])
            binding = cleaned['binding']
            if (binding is None or binding['telegram_user_id'] != user_id
                    or group_ids(binding['groups']) != selected):
                raise PersonSourceError('invalid_response')
            return cleaned
        except BrokerError as error:
            raise PersonSourceError(error.code) from None
        finally:
            broker.close()
            payload.pop('grant_token', None)

    def clear(self, target, expected_revision, current):
        payload = self._guard(target, current)
        payload['expected_revision'] = self._revision(expected_revision)
        reply = self._bell('person_source_clear', payload)
        self._guard(target, current)
        cleaned = clean_bell_reply(reply, target['name'])
        if cleaned['binding'] is not None:
            raise PersonSourceError('invalid_response')
        return cleaned
