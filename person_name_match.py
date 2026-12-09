"""Resolve one verified Telegram UID using exact names, never approximate names."""
import copy
import re
import unicodedata

PREFIXES = frozenset({'am', 'od', 'ft', 'amol', 'amdl', 'odol', 'dodl', 'ftol', 'pqol'})
_DASHES = str.maketrans({char: '-' for char in '\u2010\u2011\u2012\u2013\u2014\u2212'})
_HOURS = r'(?:08[.:]00\s*-\s*20[.:]00|11[.:]00\s*-\s*23[.:]00|20[.:]00\s*-\s*08[.:]00)'
_SHIFT = re.compile(r'(?:\s+' + _HOURS + r'|\s*\(\s*' + _HOURS + r'\s*\)|\s*\[\s*'
                    + _HOURS + r'\s*\])\s*$', re.IGNORECASE)
_BARE = re.compile(r'[^\W_]+(?:_[^\W_]+)*', re.UNICODE)
_SITE = re.compile(r'(?=[a-z0-9]*[0-9])[a-z0-9]+')


class NameMatchError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _decoration(char):
    point = ord(char)
    return (0x1F000 <= point <= 0x1FAFF or 0x2600 <= point <= 0x27BF
            or point in {0x200D, 0xFE0E, 0xFE0F})


def normalized_name(value):
    """Remove only edge emoji and a recognized trailing shift, keeping name text."""
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        return ''
    value = unicodedata.normalize('NFC', value).translate(_DASHES).strip()
    for _ in range(3):
        previous = value
        while value and (_decoration(value[0]) or value[0].isspace()):
            value = value[1:]
        while value and (_decoration(value[-1]) or value[-1].isspace()):
            value = value[:-1]
        value = _SHIFT.sub('', value).strip()
        if value == previous:
            break
    if not value or any(not char.isprintable() for char in value):
        return ''
    return re.sub(r'\s*-\s*', '-', re.sub(r'\s+', ' ', value)).casefold()


def structured_core(name):
    """An anchored department/core/site format; arbitrary middle words stay names."""
    parts = name.split('-')
    if len(parts) < 2 or parts[0] not in PREFIXES or not _BARE.fullmatch(parts[1]):
        return None
    tail = parts[2:]
    if not tail or (len(tail) == 1 and _SITE.fullmatch(tail[0])):
        return parts[1]
    if len(tail) == 2 and tail[0] == 'tt' and _SITE.fullmatch(tail[1]):
        return parts[1]
    return None


def resolve_person(employee_name, candidates):
    """Return one candidate only when every matching name refers to the same UID.

    A full typed name must match the full name. Only a bare nickname may match
    the core of a recognized structured name. Exact nicknames and structured
    matches are considered together so an exact nickname cannot hide a collision.
    """
    target = normalized_name(employee_name)
    if not target:
        raise NameMatchError('person_not_found')
    if not isinstance(candidates, list):
        raise NameMatchError('invalid_response')
    bare = bool(_BARE.fullmatch(target))
    matches = {}
    for candidate in candidates:
        if (not isinstance(candidate, dict) or not isinstance(candidate.get('user_id'), str)
                or not re.fullmatch(r'[1-9][0-9]{0,19}', candidate['user_id'])
                or not isinstance(candidate.get('username'), str)):
            raise NameMatchError('invalid_response')
        name = normalized_name(candidate['username'])
        if name and (name == target or (bare and structured_core(name) == target)):
            matches.setdefault(candidate['user_id'], candidate)
    if not matches:
        raise NameMatchError('person_not_found')
    if len(matches) != 1:
        raise NameMatchError('person_ambiguous')
    return copy.deepcopy(next(iter(matches.values())))
