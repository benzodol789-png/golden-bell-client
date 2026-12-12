"""Resolve one verified Telegram UID by exact name or the unique NAME of DEPT-NAME-SITE; never fuzzy."""
import copy
import re
import unicodedata

PREFIXES = frozenset({'am', 'od', 'ft', 'amol', 'amdl', 'odol', 'dodl', 'ftol', 'pqol'})
_DASHES = str.maketrans({char: '-' for char in '\u2010\u2011\u2012\u2013\u2014\u2212'})
_HOURS = r'(?:08[.:]00\s*-\s*20[.:]00|11[.:]00\s*-\s*23[.:]00|20[.:]00\s*-\s*08[.:]00)'
_SHIFT = re.compile(r'(?:\s+' + _HOURS + r'|\s*\(\s*' + _HOURS + r'\s*\)|\s*\[\s*'
                    + _HOURS + r'\s*\])\s*$', re.IGNORECASE)
_BARE = re.compile(r'[^\W_]+(?:_[^\W_]+)*', re.UNICODE)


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


_STRUCTURED = re.compile(
    r'(?P<dept>[a-z]+)-(?P<name>[^\W_]+(?:_[^\W_]+)*)'
    r'(?:$|-tt-(?=[a-z0-9]*[0-9])[a-z0-9]+(?![a-z0-9])'
    r'|[-\s]+(?=[a-z0-9]*[0-9])[a-z0-9]+(?![a-z0-9])|\s*[(\[])', re.UNICODE)


def structured_core(name):
    """DEPT-NAME-SITE: the NAME part, which is unique per employee.

    The department must be a known prefix and the site (the work the employee
    covers) must contain a digit; anything after the site, such as hours in
    any format or decorations, is ignored. A name of the form DEPT-NAME alone
    is accepted too.
    """
    hit = _STRUCTURED.match(name)
    return hit.group('name') if hit and hit.group('dept') in PREFIXES else None


def resolve_person(employee_name, candidates):
    """Return one candidate only when every matching name refers to the same UID.

    Names follow DEPT-NAME-SITE and NAME is unique, so a bare nickname or a
    structured program name matches any structured Telegram name with the same
    NAME, whatever its department, site or trailing text. Exact and NAME matches
    are considered together so an exact name cannot hide a collision.
    """
    target = normalized_name(employee_name)
    if not target:
        raise NameMatchError('person_not_found')
    if not isinstance(candidates, list):
        raise NameMatchError('invalid_response')
    core = target if _BARE.fullmatch(target) else structured_core(target)
    matches = {}
    for candidate in candidates:
        if (not isinstance(candidate, dict) or not isinstance(candidate.get('user_id'), str)
                or not re.fullmatch(r'[1-9][0-9]{0,19}', candidate['user_id'])
                or not isinstance(candidate.get('username'), str)):
            raise NameMatchError('invalid_response')
        name = normalized_name(candidate['username'])
        if name and (name == target or (core and structured_core(name) == core)):
            matches.setdefault(candidate['user_id'], candidate)
    if not matches:
        raise NameMatchError('person_not_found')
    if len(matches) != 1:
        raise NameMatchError('person_ambiguous')
    return copy.deepcopy(next(iter(matches.values())))
