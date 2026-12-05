"""A room context action is bound to one fresh, unambiguous online employee."""
import copy
import unittest

from room_group_target import selected_target, target_is_current


class RoomGroupTargetTests(unittest.TestCase):
    def setUp(self):
        self.state = {"connected": True, "room": "Room A", "selected_sids": ["sid-a", "sid-b"],
                      "members_cache": {"room": "Room A", "members": [
                          {"sid": "sid-a", "name": "ALICE", "status": "wait"},
                          {"sid": "sid-b", "name": "BOB", "status": "checked"},
                      ], "offline": []}}

    def test_rightclicked_sid_wins_over_existing_multiselection(self):
        target = selected_target(self.state, "sid-b")
        self.assertEqual(target, {"name": "BOB", "identity": "sid-b", "room": "Room A"})
        self.assertTrue(target_is_current(self.state, target))

    def test_guard_has_no_state_mutation_or_return_alias(self):
        before = copy.deepcopy(self.state)
        target = selected_target(self.state, "sid-a")
        target["name"] = "UNRELATED"
        target_is_current(self.state, target)
        self.assertEqual(self.state, before)

    def test_cache_from_other_room_cannot_select_or_validate(self):
        target = selected_target(self.state, "sid-a")
        self.state["members_cache"]["room"] = "Room B"
        self.assertIsNone(selected_target(self.state, "sid-a"))
        self.assertFalse(target_is_current(self.state, target))

    def test_switching_room_invalidates_even_same_sid_and_name(self):
        target = selected_target(self.state, "sid-a")
        self.state["room"] = "Room B"
        self.state["members_cache"]["room"] = "Room B"
        self.assertFalse(target_is_current(self.state, target))
        self.assertEqual(selected_target(self.state, "sid-a")["room"], "Room B")

    def test_removed_employee_is_not_selected_from_stale_highlight(self):
        target = selected_target(self.state, "sid-a")
        self.state["members_cache"]["members"] = [self.state["members_cache"]["members"][1]]
        self.assertIsNone(selected_target(self.state, "sid-a"))
        self.assertFalse(target_is_current(self.state, target))

    def test_reused_sid_with_new_name_invalidates_open_target(self):
        target = selected_target(self.state, "sid-a")
        self.state["members_cache"]["members"][0]["name"] = "CAROL"
        self.assertFalse(target_is_current(self.state, target))

    def test_reconnected_person_new_sid_requires_new_selection(self):
        target = selected_target(self.state, "sid-a")
        self.state["members_cache"]["members"][0]["sid"] = "sid-new"
        self.assertFalse(target_is_current(self.state, target))
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_disconnected_or_lobby_state_is_not_eligible(self):
        target = selected_target(self.state, "sid-a")
        for change in ({"connected": False}, {"room": None}, {"room": ""}, {"members_cache": None}):
            state = copy.deepcopy(self.state)
            state.update(change)
            with self.subTest(change=change):
                self.assertIsNone(selected_target(state, "sid-a"))
                self.assertFalse(target_is_current(state, target))

    def test_offline_pending_row_cannot_be_a_live_target(self):
        person = self.state["members_cache"]["members"].pop(0)
        person.update(offline=True, status="pending", deadline=100)
        self.state["members_cache"]["offline"].append(person)
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_offline_flag_in_active_collection_still_rejected(self):
        self.state["members_cache"]["members"][0]["offline"] = True
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_duplicate_active_display_name_rejected_for_name_keyed_draft(self):
        self.state["members_cache"]["members"].append({"sid": "sid-c", "name": "ALICE", "status": "wait"})
        self.assertIsNone(selected_target(self.state, "sid-a"))
        self.assertIsNone(selected_target(self.state, "sid-c"))
        self.assertIsNotNone(selected_target(self.state, "sid-b"))

    def test_case_and_space_variation_cannot_bypass_name_ambiguity(self):
        self.state["members_cache"]["members"].append({"sid": "sid-c", "name": " alice ", "status": "wait"})
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_offline_duplicate_name_cannot_override_other_person_draft(self):
        self.state["members_cache"]["offline"].append({"sid": "sid-c", "name": "ALICE", "offline": True})
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_duplicate_sid_is_not_resolved_by_first_match(self):
        self.state["members_cache"]["members"].append({"sid": "sid-a", "name": "CAROL", "status": "wait"})
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_sid_collision_with_offline_row_is_rejected(self):
        self.state["members_cache"]["offline"].append({"sid": "sid-a", "name": "CAROL", "offline": True})
        self.assertIsNone(selected_target(self.state, "sid-a"))

    def test_orphan_pending_identifier_cannot_be_configured(self):
        self.state["members_cache"]["members"][0]["sid"] = "orphan:old-connection"
        self.assertIsNone(selected_target(self.state, "orphan:old-connection"))

    def test_malformed_or_blank_target_is_rejected(self):
        for sid in (None, "", "unknown"):
            with self.subTest(sid=sid):
                self.assertIsNone(selected_target(self.state, sid))
        for target in (None, {}, {"name": "ALICE"}, {"room": "Room A", "identity": "sid-a", "name": ""}):
            with self.subTest(target=target):
                self.assertFalse(target_is_current(self.state, target))


if __name__ == "__main__":
    unittest.main()
