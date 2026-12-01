#!/usr/bin/env python3
"""Guest-owner integration checks for authored v0/v1/v2 scene composition."""
import argparse
import json
from pathlib import Path
from test_native import QMP
from scene_composition import load_raw_source, read_candidates, compose_legacy

CODE=bytes.fromhex('01020507010205070102060700')

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True); args=parser.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    result={}
    for version in (0,1,2):
        reference=None; rows=[]
        for mask,capacity in ((0,6),(1,6),(2,6),(3,6),(3,1)):
            with QMP(args.qemu,version,CODE,10) as vm:
                vm.set('scumm-observation-mask',mask); vm.set('scumm-observation-capacity',capacity)
                graph=read_candidates(vm,load_raw_source(CODE,version))
                assert any('actor' in c['effect_domains'] for c in graph['scene_candidates'])
                state=vm.run(); scene=json.loads(vm.get('scumm-scene-json'))
                events=json.loads(vm.get('scumm-events-json'))
                packet=compose_legacy(code=CODE,scene=scene,events=events,state=state,assumptions={'authored':True})
                assert state['retired']==4 and packet['scaffold']['actors'][0]['x']==6
                if reference is None: reference=packet['scaffold']
                else: assert packet['scaffold']==reference
                if capacity==1: assert sum(scene['observation']['dropped'])>0
                assert not packet['qualification']['history_complete']
                if mask==3 and capacity==6:
                    for next_mask in (2,1,0):
                        vm.set('scumm-observation-mask',next_mask)
                        retained_scene=json.loads(vm.get('scumm-scene-json'))
                        retained_events=json.loads(vm.get('scumm-events-json'))
                        retained=compose_legacy(code=CODE,scene=retained_scene,events=retained_events,
                                                state=vm.state(),assumptions={'authored':True})
                        assert retained['scaffold']==reference
                        assert retained['observation']['mask']==next_mask
                        assert retained['actions']['native_retirements'] and retained['actions']['native_scene_changes']
                rows.append({'mask':mask,'capacity':capacity,'dropped':scene['observation']['dropped'],
                             'candidate_count':len(graph['scene_candidates']),'actor_x':6})
        result[str(version)]=rows
    args.output.write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__': main()
