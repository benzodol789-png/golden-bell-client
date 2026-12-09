"""Automatic identity resolution must never become fuzzy name guessing."""
import unittest

from person_name_match import NameMatchError, normalized_name, resolve_person


def person(name, uid='1234567890'):
    return {'username': name, 'user_id': uid, 'evidence': []}


class NameResolutionTests(unittest.TestCase):
    def assert_code(self, name, candidates, code):
        with self.assertRaises(NameMatchError) as raised:
            resolve_person(name, candidates)
        self.assertEqual(raised.exception.code, code)

    def test_exact_full_name_ignores_only_case_separator_spacing_and_shift_decorations(self):
        samples = ['🌙 FT - ALPHA - TT - 789BET (08.00-20.00) 🎋',
                   'ft–alpha–tt–789bet 11:00-23:00', 'FT-ALPHA-TT-789BET [20.00–08.00]💧']
        for name in samples:
            with self.subTest(name=name):
                self.assertEqual(resolve_person('FT-ALPHA-TT-789BET', [person(name)])['user_id'], '1234567890')

    def test_unique_bare_nickname_matches_recognized_anchored_structures(self):
        for name in ('FT-ALPHA-TT-789BET', 'AMOL-ALPHA-iOS123', 'FTOL- ALPHA - 88OK 08.00-20.00🎋',
                     'AMDL- ALPHA-789BET', 'AM-ALPHA-789BET', 'DODL-ALPHA-AK78', 'PQOL-ALPHA-Jun88',
                     'ODOL-ALPHA'):
            with self.subTest(name=name):
                self.assertEqual(resolve_person('alpha', [person('AMOL-BETA-88OK', '222'), person(name)])['user_id'], '1234567890')

    def test_bare_collision_never_prefers_exact_alias_over_another_structured_uid(self):
        candidates = [person('ALPHA'), person('FT-ALPHA-TT-789BET', '222')]
        self.assert_code('ALPHA', candidates, 'person_ambiguous')
        self.assert_code('ALPHA', list(reversed(candidates)), 'person_ambiguous')

    def test_same_core_different_uid_site_or_department_is_ambiguous(self):
        self.assert_code('ALPHA', [person('FT-ALPHA-TT-789BET'), person('AMOL-ALPHA-88OK', '222')], 'person_ambiguous')

    def test_same_full_name_different_uids_is_ambiguous(self):
        self.assert_code('FT-ALPHA-789BET', [person('FT-ALPHA-789BET'), person('FT-ALPHA-789BET🌙', '222')], 'person_ambiguous')

    def test_same_uid_matching_multiple_representations_is_still_one_identity(self):
        result = resolve_person('ALPHA', [person('ALPHA'), person('FT-ALPHA-TT-789BET')])
        self.assertEqual(result['user_id'], '1234567890')

    def test_full_name_never_falls_back_to_core_or_similar_site(self):
        for name in ('FT-ALPHA-TT-789BE', 'ODOL-ALPHA-789BET', 'FT-ALPHA-88OK'):
            with self.subTest(name=name):
                self.assert_code(name, [person('FT-ALPHA-TT-789BET')], 'person_not_found')

    def test_substrings_prefixes_edits_and_arbitrary_unknown_structures_never_match(self):
        cases = [('ALP', 'FT-ALPHA-789BET'), ('ALPHA', 'FT-ALPHAX-789BET'),
                 ('ALPHA', 'FT-ALPXA-789BET'), ('ALPHA', 'ODOLALPHA'),
                 ('ALPHA', 'UNKNOWN-ALPHA-789BET'), ('ALPHA', 'FT-ALPHA-TEAM-789BET'),
                 ('ALPHA', 'FT-ALPHA-SUPERVISOR'), ('ALPHA', 'FT-ALPHA-BETA-789BET'),
                 ('ALPHA', 'BETA ALPHA'), ('ALPHA', 'FT-BETA-ALPHA-789BET')]
        for selected, name in cases:
            with self.subTest(selected=selected, name=name):
                self.assert_code(selected, [person(name)], 'person_not_found')

    def test_unknown_structured_name_can_still_match_its_exact_full_name(self):
        self.assertEqual(resolve_person('UNKNOWN-ALPHA-SITE', [person('unknown-alpha-site')])['user_id'], '1234567890')

    def test_unrecognized_hours_and_attached_digits_are_not_removed(self):
        for name in ('ALPHA08.00-20.00', 'ALPHA (07.00-19.00)', 'ALPHA 12.00-23.00', 'ALPHA (08.00-20.00'):
            with self.subTest(name=name):
                self.assert_code('ALPHA', [person(name)], 'person_not_found')

    def test_nonemoji_punctuation_and_interior_decorations_are_not_erased(self):
        for name in ('AL+PHA', 'AL.PHA', 'AL💧PHA', 'AL\u200dPHA', 'ALPHA!'):
            with self.subTest(name=name):
                self.assert_code('ALPHA', [person(name)], 'person_not_found')

    def test_blank_and_missing_candidate_never_resolve(self):
        for name in ('', '  ', '🌙', '\u200d'):
            self.assert_code(name, [person('ALPHA')], 'person_not_found')
        self.assert_code('ALPHA', [], 'person_not_found')

    def test_result_does_not_alias_verified_candidate_list(self):
        candidates = [person('FT-ALPHA-789BET')]
        found = resolve_person('ALPHA', candidates)
        found['user_id'] = '222'
        self.assertEqual(candidates[0]['user_id'], '1234567890')


if __name__ == '__main__':
    unittest.main()
