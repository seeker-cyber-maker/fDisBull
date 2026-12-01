#!/usr/bin/env python3
"""Host checks for actor-query graph assertions; no guest is started."""
import unittest

from test_actor_queries_native import assert_candidate_metadata, assert_query_candidates, assert_query_graph


class ActorQueryGraphTests(unittest.TestCase):
    def test_legacy_nonposition_getter_defaults_missing_details_to_empty(self):
        instruction={'opcode':0x71,'args':[[2,40,1],[1,40,1]],
                     'effect_domains':['actor'],'effect_access':'read','subject_operand':1}
        candidate={'effect_domains':['actor'],'effect_access':'read','effect_details':[]}
        assert_candidate_metadata(instruction,candidate)

    def test_current_actor_getter_includes_destination(self):
        instruction={'opcode':0x71,'args':[[2,40,1],[1,40,1]],
                     'effect_domains':['actor','variable'],'effect_access':'write','subject_operand':1,
                     'effect_details':[{'domain':'actor','access':'read','condition':'actor_query','target_operand':1},
                                       {'domain':'variable','access':'write','condition':'query_result','target_operand':0}]}
        candidate={'effect_domains':instruction['effect_domains'],'effect_access':'write','effect_details':instruction['effect_details']}
        assert_query_graph(instruction,2)
        assert_candidate_metadata(instruction,candidate)

    def test_position_query_keeps_required_exact_effect_details(self):
        instruction={'opcode':0x43,'args':[[2,40,1],[1,40,1]],
                     'effect_domains':['actor','object','resource','variable'],
                     'effect_access':'write','subject_operand':1,
                     'effect_details':[{'domain':'actor','access':'read','condition':'actor_or_owner_position','target_operand':1},
                                       {'domain':'object','access':'read','condition':'object_position','target_operand':1},
                                       {'domain':'resource','access':'read','condition':'object_obcd_position','target_operand':1},
                                       {'domain':'variable','access':'write','condition':'query_result','target_operand':0}]}
        candidate={'effect_domains':instruction['effect_domains'],'effect_access':'write',
                   'effect_details':instruction['effect_details']}
        assert_query_graph(instruction,2)
        assert_candidate_metadata(instruction,candidate)

    def test_variable_only_fixed_zero_query_has_no_scene_candidate(self):
        nodes=[
            {'source':{'pc':0},'instruction':{'effect_domains':['variable']}},
            {'source':{'pc':3},'instruction':{'effect_domains':['actor','object','resource','variable']}},
        ]
        candidates={3:{'anchor':{'pc':3}}}
        assert_query_candidates(nodes,candidates)


if __name__=='__main__':
    unittest.main()
