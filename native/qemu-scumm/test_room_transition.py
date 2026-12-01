"""Synthetic tests for the SCUMM v2 room transition contract."""
from copy import deepcopy
from hashlib import sha256
import unittest
import room_transition as rt

SOURCE = {"version": 2, "profile": "amiga-v2-isolated"}

def room(room_id, exit_span=None, entry_span=None):
    data = f"room-{room_id}".encode()
    return {"source": SOURCE, "room": {"id": room_id, "sha256": sha256(data).hexdigest()},
        "room_scripts": {"exit": exit_span, "entry": entry_span},
        "object_directory": {"count": 2}, "walkboxes": {"admitted": True},
        "dimensions_pixels": {"width": 320, "height": 144},
        "qualification": {"whole_resource_identity_checked": True}}

class TransitionTests(unittest.TestCase):
    def plan(self, old=None, new=None, global5=True):
        new = new or room(2, entry_span={"offset": 90, "size": 8})
        return rt.plan_room_transition(current_room=old, target_room=new,
            target_resource_sha256=new["room"]["sha256"], source=SOURCE,
            global_script_5_available=global5)
    def receipt(self, plan, phase):
        return {"index": phase["index"], "phase": phase["phase"], "status": "committed",
            "plan_sha256": plan["plan_sha256"], "evidence": deepcopy(phase["evidence_contract"])}
    def test_initial_room_has_no_old_room_exit(self):
        p = self.plan()
        self.assertEqual(p["phases"][0]["phase"], "run_old_room_exit")
        self.assertFalse(p["phases"][0]["required"])
        self.assertTrue(p["semantics"]["movement_is_not_implied"])
        self.assertFalse(p["semantics"]["native_execution_performed"])
    def test_exit_entry_and_global5_are_separate_phases(self):
        p = self.plan(old=room(1, exit_span={"offset": 80, "size": 10}))
        names = [x["phase"] for x in p["phases"] if x["required"]]
        self.assertEqual(names[:6], ["run_old_room_exit", "stop_room_owned_scripts",
            "release_room_owned_resources", "publish_current_room",
            "admit_target_room", "parse_target_room"])
        self.assertLess(names.index("publish_current_room"), names.index("admit_target_room"))
        self.assertLess(names.index("admit_target_room"), names.index("parse_target_room"))
        self.assertLess(names.index("parse_target_room"), names.index("rebuild_room_state"))
        self.assertLess(names.index("rebuild_room_state"), names.index("reset_room_objects"))
        self.assertLess(names.index("reset_room_objects"), names.index("initialize_camera_and_actors"))
        self.assertLess(names.index("initialize_camera_and_actors"), names.index("run_target_entry_script"))
        self.assertIn("run_target_entry_script", names)
        self.assertEqual(names[-2:], ["run_global_script_5", "complete"])
        phases = {x["phase"]: x for x in p["phases"]}
        self.assertEqual(phases["stop_room_owned_scripts"]["evidence_contract"]["timing"], "after_old_room_exit")
        self.assertTrue(phases["stop_room_owned_scripts"]["evidence_contract"]["global_scripts_preserved"])
        self.assertFalse(phases["release_room_owned_resources"]["evidence_contract"]["resource_cache_eviction_implied"])
        self.assertEqual(phases["publish_current_room"]["evidence_contract"]["reference_timing"],
                         "before_target_resource_admission")
        self.assertTrue(phases["rebuild_room_state"]["evidence_contract"]["subblocks_reset_before_room_objects"])

    def test_plan_is_reference_order_not_native_preflight_or_atomicity(self):
        p = self.plan()
        self.assertEqual(p["semantics"]["phase_order_basis"], "pinned_reference_effect_order")
        self.assertFalse(p["semantics"]["native_preflight_or_atomicity_claimed"])
        self.assertFalse(p["semantics"]["native_execution_performed"])

    def test_legacy_phase_order_and_its_receipts_are_rejected(self):
        plan = self.plan(old=room(1, exit_span={"offset": 80, "size": 10}))
        old_order = ["run_old_room_exit", "stop_room_owned_scripts",
            "release_room_owned_resources", "admit_target_room", "parse_target_room",
            "reset_room_objects", "rebuild_room_state", "initialize_camera_and_actors",
            "publish_current_room", "run_target_entry_script", "run_global_script_5", "complete"]
        phases = {phase["phase"]: phase for phase in plan["phases"]}
        plan["phases"] = []
        for name in old_order:
            phase = deepcopy(phases[name])
            phase["index"] = len(plan["phases"])
            plan["phases"].append(phase)
        plan["plan_sha256"] = rt._plan_digest(plan)
        legacy_receipts = [self.receipt(plan, phase) for phase in plan["phases"] if phase["required"]]
        with self.assertRaises(rt.TransitionError):
            rt.validate_phase_receipts(plan, legacy_receipts)

    def test_room_zero_and_plain_load_room_boundaries_are_explicit(self):
        p = self.plan()
        self.assertFalse(p["semantics"]["target_room_zero_modeled"])
        self.assertTrue(p["semantics"]["initial_room_zero_is_no_resource_state"])
        self.assertFalse(p["semantics"]["plain_load_room_places_or_moves_ego"])
        camera = next(x for x in p["phases"] if x["phase"] == "initialize_camera_and_actors")
        self.assertEqual(camera["evidence_contract"]["v2_camera_mode"], "normal")
        self.assertEqual(camera["evidence_contract"]["v2_camera_x"], "preserved_by_start_scene")
        self.assertFalse(camera["evidence_contract"]["ego_placement_or_walk_implied"])
    def test_missing_entry_is_optional_but_global5_remains_required(self):
        p = self.plan(new=room(2), global5=False)
        required = {x["phase"]: x["required"] for x in p["phases"]}
        self.assertFalse(required["run_target_entry_script"])
        self.assertTrue(required["run_global_script_5"])
        self.assertFalse(p["phases"][-2]["evidence_contract"]["available_at_plan_creation"])

    def test_unavailable_global5_cannot_be_committed(self):
        p = self.plan(new=room(2), global5=False)
        required = [x for x in p["phases"] if x["required"]]
        before_global5 = [self.receipt(p, x) for x in required[:-2]]
        pending = rt.validate_phase_receipts(p, before_global5)
        self.assertFalse(pending["complete"])
        self.assertEqual(pending["next_required_phase"], "run_global_script_5")
        with self.assertRaisesRegex(rt.TransitionError, "global script 5 is unavailable"):
            rt.validate_phase_receipts(p, before_global5 + [self.receipt(p, required[-2])])
    def test_receipts_must_be_ordered_and_source_bound(self):
        p = self.plan(); required = [x for x in p["phases"] if x["required"]]
        good = [self.receipt(p, x) for x in required[:3]]
        self.assertEqual(rt.validate_phase_receipts(p, good)["next_required_phase"], required[3]["phase"])
        bad = deepcopy(good); bad[1]["plan_sha256"] = "0" * 64
        with self.assertRaises(rt.TransitionError): rt.validate_phase_receipts(p, bad)
        with self.assertRaises(rt.TransitionError): rt.validate_phase_receipts(p, [good[1]])
    def test_missing_phase_is_never_treated_as_complete(self):
        p = self.plan(); receipts = [self.receipt(p, x) for x in p["phases"] if x["required"]]
        result = rt.validate_phase_receipts(p, receipts[:-1])
        self.assertFalse(result["complete"])
        self.assertEqual(result["next_required_phase"], "complete")
    def test_target_hash_and_profile_mismatch_are_rejected(self):
        new = room(2)
        with self.assertRaises(rt.TransitionError):
            rt.plan_room_transition(current_room=None, target_room=new, target_resource_sha256="0"*64,
                source=SOURCE, global_script_5_available=False)
        with self.assertRaises(rt.TransitionError):
            rt.plan_room_transition(current_room=None, target_room=new,
                target_resource_sha256=new["room"]["sha256"],
                source={"version": 1, "profile": "amiga-v2-isolated"}, global_script_5_available=False)
    def test_tampered_plan_definition_is_rejected(self):
        p = self.plan()
        p["phases"][3]["evidence_contract"]["room_id"] = 99
        with self.assertRaises(rt.TransitionError): rt.validate_phase_receipts(p, [])
    def test_old_room_must_share_version_profile(self):
        old = room(1); old["source"] = {"version": 1, "profile": "amiga-v2-isolated"}
        with self.assertRaises(rt.TransitionError): self.plan(old=old)

if __name__ == "__main__": unittest.main()
