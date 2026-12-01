#!/usr/bin/env python3
"""Independent immutable-view long instruction/TCG/cache checks.

Authored actor-name strings exercise 3-page spans and the complete 64KiB
instruction boundary. QEMU owns parsing/execution; no host bytecode executor.
The sole guest owner runs this finite driver.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_names_composition import compose_actor_names
from events3_composition import load_full_view, load_full_scheduler_views, compose_events3
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_full_scheduler_native import make_catalog, start_pass
from test_native import QMP, expect


def name_instruction(size):
    text=bytearray(b'A'*(size-5))
    text[200:204]=bytes.fromhex('ff040000')
    return bytes.fromhex('13010003')+text+b'\0'


def capture(q,path,scripts):
    state=q.state();encoded=path.read_bytes()
    if len(scripts)>1:
        resources=json.loads(q.get('scumm-full-resources-json'))
        bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=encoded,state=state,
            resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
    else:
        bank=load_full_view(scripts[1],encoded,state)
    names=compose_actor_names(catalog_bytes=encoded,state=state,
        names=json.loads(q.get('scumm-full-actor-names-json')),bank=bank)
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,names,journal


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('receipt must remain outside checkout')
    binary_hash=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    cross=bytes.fromhex('18fb0f')+b'\xee'*4091+name_instruction(7005)+b'\0'
    cases=(('three_pages',{1:cross},4094,7005,3,3),
           ('near_maximum',{1:name_instruction(65535)+b'\0'},0,65535,3,2),
           ('maximum',{1:name_instruction(65536)},0,65536,2,1),
           ('child_maximum',{1:bytes.fromhex('4202462800'),2:name_instruction(65535)+b'\0'},0,65535,3,5))
    for name,scripts,pc,extent,status,retired in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-long-native-') as tmp:
                base=Path(tmp)
                if len(scripts)>1:
                    path,_=make_catalog(base,scripts);cat=json.loads(path.read_bytes())
                else:
                    path=base/'catalog.json'
                    cat=dict(schema='fdisbull-scumm-full-catalog-1',version=2,dialect='classic',
                        code_size=len(scripts[1]),code_sha256=sha256(scripts[1]).hexdigest(),
                        variable_count=128,cutscene_exit_key=-1,game_hooks='none',resources=[])
                cat['actor_context']=context_rows();cat['actor_context'].update(names_enabled=True,name_translation=False)
                path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                with QMP(args.qemu,2,scripts[1],10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    if name=='maximum':q.set('scumm-step-budget',1)
                    initial,bank,_,_=capture(q,path,scripts)
                    graph=read_candidates(q,bank,source=('view',1))
                    ident=2 if len(scripts)>1 else 1
                    node=next(row for row in graph['nodes'] if row['source']['id']==ident and row['source']['pc']==pc)
                    expect(node['instruction']['size'],extent,name+' complete native extent')
                    expect(len(bytes.fromhex(node['instruction']['bytes'])),extent,name+' exact decode bytes')
                    logical=None
                    for reset in (None,'scumm-restart','system_reset'):
                        if reset=='scumm-restart':q.set(reset,True)
                        elif reset=='system_reset':q.reset()
                        if reset:
                            state,_,empty,_=capture(q,path,scripts)
                            expect(all(not row['present'] for row in empty['names']),True,'reset clears names')
                        start_pass(q) if len(scripts)>1 else q.run()
                        state,_,names,journal=capture(q,path,scripts)
                        expect((state['status'],state['retired']),(status,retired),name+' exact completion')
                        if name=='maximum':expect(state['pc'],65536,'logical PC never wraps at64KiB')
                        if len(scripts)>1:expect(state['vars'][40],1,'long child returns to caller once')
                        row=names['names'][1]
                        expect((row['source']['view_id'],row['instruction_pc'],row['start'],row['size']),
                               (ident,pc,pc+4,extent-4),name+' source-bound name span')
                        current=(state['vars'],row)
                        if logical is None:logical=current
                        else:expect(current,logical,'cached translations preserve state across resets')
                        retirements=[r for r in journal['witnesses'] if r['channel']==0]
                        expect(len(retirements),retired if mask&1 else 0,'retirement capture mask')
                        if mask&1:
                            event=next(r for r in retirements if r['source']['id']==ident and r['pc']==pc)
                            expect(event['decoded']['size'],extent,'event full logical extent')
                            expect(bytes.fromhex(event['bytes']),scripts[ident][pc:pc+extent],'event immutable full bytes')
                results.append(dict(case=name,mask=mask,passed=True,extent=extent,pc=pc,resets=2))
    expect(sha256(args.qemu.read_bytes()).hexdigest(),binary_hash,'unchanged binary')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-long-instruction-test-1',binary_sha256=binary_hash,cases=results),stream,indent=2)
        stream.write('\n')
    print('long instruction native checks passed:16 mask/case contexts, two resets each')


if __name__=='__main__':main()
