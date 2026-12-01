#!/usr/bin/env python3
"""Authored full range semantics and 513-byte framing; guest owner runs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_events3
from full_range_fixtures import RANGE_CASES
from test_native import QMP,expect,sha256_file

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args(); assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    out=[];binary=sha256_file(args.qemu)
    for case in RANGE_CASES:
        for version in (1,2):
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-range-') as tmp:
                    path=Path(tmp)/'catalog.json';cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,
                        'dialect':'classic','code_sha256':sha256(case.code).hexdigest(),'code_size':len(case.code),
                        'variable_count':case.variable_count,'cutscene_exit_key':case.cutscene_exit_key,
                        'game_hooks':'none','resources':[]}
                    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                    with QMP(args.qemu,version,case.code,10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);q.run()
                        state=json.loads(q.get('scumm-full-state-json'))
                        expect((state['status'],state['fault'],state['retired']),
                               (case.status,case.fault,case.retired),'range terminal status')
                        expect(state['vars'],list(case.expected_vars),'complete range variable vector')
                        packet=compose_events3(bank=load_full_view(case.code,path.read_bytes(),state),
                             journal=json.loads(q.get('scumm-events3-json')),scene=state)
                        records=[r for r in packet['witnesses'] if r['channel']==0]
                        if mask&1 and case.retired:
                            expect(len(records),case.retired,'retirement count')
                            expect([(w['index'],w['before'],w['after']) for w in records[0]['writes']],
                                   list(case.expected_writes),'complete ordered range write history')
                            if case.name=='word_max':
                                expect((len(records[0]['bytes']),records[0]['decoded']['payload_size']),
                                       (1026,510),'513-byte native disassembly witness')
                        else: expect(len(records),0,'masked or failed disassembly')
                        q.set('scumm-restart',True);reset=json.loads(q.get('scumm-full-state-json'))
                        expect((reset['pc'],reset['retired'],reset['vars']),
                               (0,0,[0]*case.variable_count),'range restart')
                    out.append({'case':case.name,'version':version,'dialect':'classic','mask':mask,
                                'code_sha256':sha256(case.code).hexdigest(),'status':case.status,
                                'fault':case.fault,'retired':case.retired,
                                'witness_code_hex':case.code.hex(),
                                'outcome':'executed' if state['status']==3 else 'dependency' if state['status']==6 else 'fault',
                                'witnesses':packet['witnesses'],
                                'vars_sha256':sha256(json.dumps(list(case.expected_vars),separators=(',',':')).encode()).hexdigest(),
                                'writes_sha256':sha256(json.dumps(list(case.expected_writes),separators=(',',':')).encode()).hexdigest(),
                                'passed':True,'reset_verified':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged during range batch')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-scumm-full-range-test-receipt-1',
       'binary_sha256':binary,'cases':out},f,indent=2);f.write('\n')

if __name__=='__main__':main()
