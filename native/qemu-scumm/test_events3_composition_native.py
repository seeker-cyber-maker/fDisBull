#!/usr/bin/env python3
"""Authored native events-3 consumer checks; guest controller executes."""
import argparse
import json
from pathlib import Path
from test_native import QMP
from scene_composition import load_raw_source, compose_legacy
from events3_composition import compose_events3

CODE=bytes.fromhex('010205070102060700')

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True); args=parser.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    summary=[]
    for version in (0,1,2):
        for mask,capacity in ((0,8),(1,8),(2,8),(3,8),(3,1)):
            with QMP(args.qemu,version,CODE,10) as vm:
                vm.set('scumm-events3-enabled',True); vm.set('scumm-observation-mask',mask)
                vm.set('scumm-observation-capacity',capacity); state=vm.run()
                scene=json.loads(vm.get('scumm-scene-json')); events=json.loads(vm.get('scumm-events-json'))
                composed=compose_legacy(code=CODE,scene=scene,events=events,state=state,assumptions={'authored':True})
                journal=json.loads(vm.get('scumm-events3-json'))
                packet=compose_events3(bank=load_raw_source(CODE,version),journal=journal,scene=composed)
                assert packet['qualification']['coverage']=='partial'
                if capacity==1: assert sum(packet['observation']['dropped'])>0
                if mask==3 and capacity==8:
                    assert any(w['channel']==1 and w['change']['field_name']=='x' for w in packet['witnesses'])
                    for later in (2,1,0):
                        vm.set('scumm-observation-mask',later)
                        scene=json.loads(vm.get('scumm-scene-json')); events=json.loads(vm.get('scumm-events-json'))
                        composed=compose_legacy(code=CODE,scene=scene,events=events,state=vm.state(),assumptions={'authored':True})
                        retained=compose_events3(bank=load_raw_source(CODE,version),
                            journal=json.loads(vm.get('scumm-events3-json')),scene=composed)
                        assert retained['observation']['mask']==later and len(retained['witnesses'])==len(packet['witnesses'])
                summary.append({'version':version,'mask':mask,'capacity':capacity,'records':len(packet['witnesses'])})
    args.output.write_text(json.dumps(summary,indent=2)+'\n')

if __name__=='__main__': main()
