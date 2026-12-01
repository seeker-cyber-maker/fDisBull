#!/usr/bin/env python3
"""Pinned exact one-byte stop/no-op dispatch aliases; guest owner runs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view, compose_events3
from test_native import QMP,expect,sha256_file

from full_alias_fixtures import STOP_V0,STOP,DUMMY,CLASSIC_SWITCH

def validate_registry(path):
    data=json.loads(path.read_text()); by_name={h['handler']:h['opcodes_by_version'] for h in data['handlers']}
    expect(data['reference_commit'],'38af1883a2eb7a622c31bfc3708888bbcc47db48','pinned registry commit')
    for version in range(3):
        expect(tuple(by_name['o5_stopObjectCode'][str(version)]),(0,160),'stop-object registry')
        expect(tuple(by_name['o_stopCurrentScript'][str(version)]),STOP_V0 if version==0 else (), 'v0 stop registry')
        expect(tuple(by_name['o2_dummy'][str(version)]),DUMMY[version],'dummy registry')
        expect(tuple(by_name['o2_switchCostumeSet'][str(version)]),CLASSIC_SWITCH[version],'classic switch registry')

def run(q,code,version,mask):
    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',64);q.run()
    state=json.loads(q.get('scumm-full-state-json'));return state

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--registry',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):p.error('receipt must be outside checkout')
    validate_registry(args.registry);binary=sha256_file(args.qemu);rows=[]
    for version in range(3):
        jobs=[('stop',opcode,bytes([opcode,0x46,20,0])) for opcode in STOP[version]]
        jobs.extend(('noop',opcode,bytes([opcode,0x46,20,0])) for opcode in DUMMY[version]+CLASSIC_SWITCH[version])
        for kind,opcode,code in jobs:
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-alias-') as tmp:
                    path=Path(tmp)/'catalog.json';cat={'schema':'fdisbull-scumm-full-catalog-1',
                      'version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),
                      'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
                    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                    with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                        result=run(q,code,version,mask)
                        expect((result['status'],result['pc'],result['retired'],result['vars'][20]),
                               (3,1,1,0) if kind=='stop' else (3,4,3,1),f'{kind} {opcode:02x} behavior')
                        packet=compose_events3(bank=load_full_view(code,path.read_bytes(),result),
                            journal=json.loads(q.get('scumm-events3-json')),scene=result)
                        disasm=[r for r in packet['witnesses'] if r['channel']==0]
                        expect([r['opcode'] for r in disasm],([opcode] if kind=='stop' else [opcode,0x46,0]) if mask&1 else [],
                               'exact native opcode retirements')
                        q.set('scumm-restart',True);reset=json.loads(q.get('scumm-full-state-json'))
                        expect((reset['pc'],reset['retired'],reset['vars'][20]),(0,0,0),'restart isolation')
                rows.append({'version':version,'dialect':'classic','opcode':opcode,'kind':kind,'mask':mask,
                             'code_sha256':sha256(code).hexdigest(),'passed':True,'reset_verified':True,
                             'asserted':{'status':3,'pc':1 if kind=='stop' else 4,
                                         'retired':1 if kind=='stop' else 3,'var20':0 if kind=='stop' else 1,
                                         'disasm':([opcode] if kind=='stop' else [opcode,0x46,0]) if mask&1 else []},
                             'witness_code_hex':code.hex(),'outcome':'executed','status':result['status'],
                             'fault':result['fault'],'retired':result['retired'],'witnesses':packet['witnesses']})
    expect(sha256_file(args.qemu),binary,'binary unchanged during alias batch')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-scumm-full-alias-receipt-1',
       'binary_sha256':binary,'registry_sha256':sha256(args.registry.read_bytes()).hexdigest(),'cases':rows},f,indent=2);f.write('\n')

if __name__=='__main__':main()
