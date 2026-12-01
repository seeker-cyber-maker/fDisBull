#!/usr/bin/env python3
"""Independent full-catalog native semantics, executed by the guest owner.

All fixtures are authored. Receipts qualify exact version/dialect/mask and
record assertions, not blanket opcode or game compatibility.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from full_runtime_fixtures import CASES
from events3_composition import compose_events3, compose_full_snapshot, load_full_view, SceneInputError
from scene_composition import read_candidates
from test_native import QMP, CheckFailure, expect, sha256_file

MASKS=(0,1,2,3)

def source_fingerprint():
    base=Path(__file__).resolve().parent
    files=sorted((base/'overlay/target/scumm').glob('*.[ch]'))
    files.extend([base/'overlay/hw/scumm/scumm-test.c',base/'test_native.py',base/'full_runtime_fixtures.py',
                  base/'events3_composition.py',base/'scene_composition.py',Path(__file__).resolve()])
    return {str(path.relative_to(base)):sha256_file(path) for path in sorted(files)}

def catalog_file(base, case, version):
    catalog={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
             'code_sha256':sha256(case.code).hexdigest(),'code_size':len(case.code),
             'variable_count':128,'cutscene_exit_key':case.cutscene_exit_key,
             'game_hooks':'none','resources':[]}
    if case.object_rows:
        catalog.update(object_table_count=len(case.object_rows),copy_protection=True,
                       objects=[{'id':i,'kind':'foreground','table_index':i,'owner':owner,'state':state}
                                for i,(owner,state) in enumerate(case.object_rows)])
    path=base/'full-catalog.json'; path.write_text(json.dumps(catalog,sort_keys=True)+'\n')
    return path,catalog

def full_state(q): return json.loads(q.get('scumm-full-state-json'))

def check_objects(q,case,catalog_hash,*,reset=False):
    if not case.object_rows: return None
    objects=json.loads(q.get('scumm-full-objects-json'))
    expect((objects['schema'],objects['catalog_sha256'],objects['count']),
           ('fdisbull-scumm-full-objects-1',catalog_hash,len(case.object_rows)),'object table identity')
    rows=case.object_rows if reset or not case.object_final_rows else case.object_final_rows
    expected=[{'id':i,'kind':'foreground','owner':owner,'state':state}
              for i,(owner,state) in enumerate(rows)]
    expect(objects['objects'],expected,'object table state')
    return objects

def check_state(state,case,version,catalog_hash):
    expect(state['schema'],'fdisbull-scumm-full-state-1','full profile schema')
    expect((state['version'],state['dialect'],state['catalog_sha256'],state['sha256'],state['size'],state['variable_count']),
           (version,'classic',catalog_hash,sha256(case.code).hexdigest(),len(case.code),128),'full profile source identity')
    expect((state['status'],state['fault'],state['pc'],state['retired']),
           (case.status,case.fault,case.pc,case.retired),f'{case.name} terminal state')
    expect(len(state['vars']),128,'full variable count')
    for index,value in case.expected_vars: expect(state['vars'][index],value,f'{case.name} variable {index}')
    return {'status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],
            'vars':{str(i):state['vars'][i] for i,_ in case.expected_vars}}

def check_budget(q,case,version,catalog_hash):
    """Resume the signed scalar fixture through each instruction exactly once."""
    q.set('scumm-step-budget',1)
    expected=((4,-1,0),(8,1,0),(12,0,0),(14,0,1),(16,0,0),(17,0,0))
    for index,(pc,var40,var20) in enumerate(expected,1):
        q.run(); state=full_state(q)
        expect((state['pc'],state['retired'],state['status'],state['vars'][40],state['vars'][20]),
               (pc,index,3 if index==6 else 2,var40,var20),'budget resume state')
    check_state(full_state(q),case,version,catalog_hash)

def run_case(q,case):
    q.run()
    if case.yield_after:
        state=full_state(q)
        expect((state['pc'],state['status'],state['retired'],state['vars'][20]),(3,4,2,1),
               'yield boundary and state')
        q.run()

def check_events(q,case,state,catalog_bytes,mask):
    bank=load_full_view(case.code,catalog_bytes,state)
    journal=json.loads(q.get('scumm-events3-json'))
    packet=compose_events3(bank=bank,journal=journal,scene=state)
    disasm=[r for r in packet['witnesses'] if r['channel']==0]
    expect(len(disasm),case.retired if mask & 1 else 0,'retirement journal count')
    for row in disasm:
        expect((row['source']['kind'],row['source']['id']),(3,state['view_id']),'full view identity')
        expect(row['selected_mask'],mask,'historical selected mask')
    if mask & 1 and case.name=='signed_scalar':
        first=disasm[0]
        expect((first['resolved_signed'],first['has_destination'],first['destination'],
                first['destination_before'],first['destination_after']),([0,-1],True,40,0,-1),
               'signed move witness')
    if mask & 1 and case.name=='wide_variable_operands':
        add=next(row for row in disasm if row['opcode']==0xda)
        expect((add['resolved_signed'],add['destination_before'],add['destination_after']),
               ([-1,65536],-1,65535),'full-width variable witness')
    if case.status in (5,6):
        assert all(row['pc']!=case.pc for row in disasm), 'failed instruction incorrectly retired'
    return journal,packet

def check_catalog_rejections(binary):
    code=b'\x00'; valid_objects=[{'id':0,'kind':'foreground','table_index':0,'owner':0,'state':0},
                                 {'id':1,'kind':'foreground','table_index':1,'owner':7,'state':2}]
    attempts=(
        ('schema',{'schema':'bad'},{}),
        ('dialect',{'dialect':'unknown'},{}),
        ('code_hash',{'code_sha256':'0'*64},{}),
        ('version',{'version':1},{}),
        ('resources',{'resources':[{'id':1}]},{}),
        ('count_bool',{'variable_count':True},{}),
        ('key_sentinel',{'variable_count':300,'cutscene_exit_key':255},{}),
        ('key_out_of_range',{'cutscene_exit_key':128},{}),
        ('game_hooks',{'game_hooks':'unknown'},{}),
        ('profile_conflict',{}, {'root_slot':True}),
        ('object_missing_rows',{'object_table_count':2,'copy_protection':True},{}),
        ('object_missing_count',{'objects':valid_objects,'copy_protection':True},{}),
        ('object_missing_protection',{'object_table_count':2,'objects':valid_objects},{}),
        ('object_disabled_protection',{'object_table_count':2,'objects':valid_objects,'copy_protection':False},{}),
        ('object_duplicate',{'object_table_count':2,'objects':[valid_objects[0],valid_objects[0]],'copy_protection':True},{}),
        ('object_bool_id',{'object_table_count':2,'objects':[valid_objects[0],{**valid_objects[1],'id':True}],
                           'copy_protection':True},{}),
        ('object_owner_range',{'object_table_count':2,'objects':[valid_objects[0],{**valid_objects[1],'owner':256}],
                               'copy_protection':True},{}),
    )
    for name,change,options in attempts:
        with tempfile.TemporaryDirectory(prefix='scumm-full-invalid-') as tmp:
            base=Path(tmp); path=base/'catalog.json'
            data={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                  'code_sha256':sha256(code).hexdigest(),'code_size':len(code),
                  'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
            data.update(change);path.write_text(json.dumps(data)+'\n')
            q=QMP(binary,2,code,10,full_catalog=path,**options)
            try:
                with q: pass
            except CheckFailure as exc:
                if 'deadline' in str(exc): raise CheckFailure(name+' hung instead of rejecting') from exc
                expect(q.process.returncode if q.process else None,1,name+' clean validation exit')
                expected='SCUMM full-catalog cannot be combined' if name=='profile_conflict' else 'SCUMM_FULL:'
                if expected not in str(exc): raise CheckFailure(name+' missing admission diagnostic') from exc
            else: raise CheckFailure(name+' invalid catalog admitted')
    return [name for name,_,_ in attempts]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--case',action='append',default=[]);args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        p.error('receipt must be outside the source checkout')
    unknown=set(args.case)-{case.name for case in CASES}
    if unknown: p.error('unknown cases: '+', '.join(sorted(unknown)))
    source_before=source_fingerprint(); binary_hash=sha256_file(args.qemu)
    receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1','cases':[],
             'binary_sha256':binary_hash,'source_files':source_before,
             'source_relation':'co-present source fingerprint; build provenance requires independent evidence'}
    receipt['catalog_rejections']=check_catalog_rejections(args.qemu)
    for case in CASES:
        if args.case and case.name not in args.case: continue
        for version in case.versions:
            baseline=None; baseline_snapshot=None
            for mask in MASKS:
                with tempfile.TemporaryDirectory(prefix='scumm-full-') as tmp:
                    path,_=catalog_file(Path(tmp),case,version); catalog_hash=sha256(path.read_bytes()).hexdigest()
                    with QMP(args.qemu,version,case.code,10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                        if case.name=='signed_scalar' and mask==3:
                            graph=read_candidates(q,load_full_view(case.code,path.read_bytes(),full_state(q)))
                            expect(graph['qualification']['dialect_source'],'source-decode-2','full view graph dialect')
                            expect(len(graph['nodes']),6,'full scalar source graph')
                        if case.name.startswith('sentence_selector_'):
                            before=full_state(q); q.set('scumm-source-pc',case.pc); q.set('scumm-decode-limit',1)
                            page=json.loads(q.get('scumm-full-source-decode-json'))
                            expect(page['schema'],'fdisbull-scumm-source-decode-2','full source decode schema')
                            expect((page['stop'],page['records'][0]['framing']),('context_required','value_dependent'),
                                   'context-dependent source framing')
                            expect([(a['condition'],a['fault']) for a in page['records'][0]['frame_alternatives']],
                                   [('selector_is_fc_or_fb',0),('selector_other',2)],'EOF frame alternatives')
                            expect(full_state(q),before,'source decode preserves full state')
                        run_case(q,case); state=full_state(q); actual=check_state(state,case,version,catalog_hash)
                        objects=check_objects(q,case,catalog_hash)
                        composed=compose_full_snapshot(code=case.code,catalog_bytes=path.read_bytes(),
                                                       state=state,objects=objects)
                        if baseline_snapshot is None: baseline_snapshot=composed['scaffold']
                        else: expect(composed['scaffold'],baseline_snapshot,'full snapshot observer invariance')
                        if objects is not None:
                            expect(composed['scaffold']['objects'],objects['objects'],'current object snapshot composition')
                            if case.name=='object_variable_operand':
                                expect(composed['scaffold']['objects'][1]['state'],4,'changed current object state')
                                for tamper in ('value','epoch'):
                                    altered=deepcopy(objects)
                                    if tamper=='value': altered['objects'][1]['state']^=1
                                    else: altered['epoch']+=1
                                    try: compose_full_snapshot(code=case.code,catalog_bytes=path.read_bytes(),
                                                               state=state,objects=altered)
                                    except SceneInputError: pass
                                    else: raise CheckFailure(tamper+' object tampering unexpectedly accepted')
                        original_journal,original_packet=check_events(q,case,state,path.read_bytes(),mask)
                        if case.name=='object_state_bits_and_branches' and mask & 2:
                            changes=[r['change'] for r in original_journal['records'] if r['channel']==1 and
                                     r['change']['domain']=='object' and r['change']['field']==2 and
                                     r['change']['subject']==1]
                            expect([(c['before'],c['after']) for c in changes],
                                   [(0,4),(4,0),(0,2),(2,3),(3,1),(1,0)],'object state history')
                        # Masks may change journals, never the architectural result.
                        if baseline is None: baseline=actual
                        else: expect(actual,baseline,f'{case.name} observer invariance')
                        if mask==3:
                            for next_mask in (2,1,0):
                                q.set('scumm-observation-mask',next_mask)
                                switched=full_state(q)
                                expect(check_state(switched,case,version,catalog_hash),actual,
                                       'mode changes preserve architectural state')
                                retained=json.loads(q.get('scumm-events3-json'))
                                expect(retained['records'],original_journal['records'],'mask change retains journal')
                                compose_events3(bank=load_full_view(case.code,path.read_bytes(),switched),
                                                journal=retained,scene=switched)
                        q.set('scumm-restart',True); reset=full_state(q)
                        expect((reset['pc'],reset['retired'],reset['status']),(0,0,0),'restart state')
                        expect(reset['vars'],[0]*128,'restart variables')
                        check_objects(q,case,catalog_hash,reset=True)
                        if case.name=='signed_scalar' and mask==3:
                            check_budget(q,case,version,catalog_hash)
                        else:
                            run_case(q,case); expect(check_state(full_state(q),case,version,catalog_hash),actual,'restart replay')
                receipt['cases'].append({'case':case.name,'version':version,'dialect':'classic','mask':mask,
                    'code_sha256':sha256(case.code).hexdigest(),'catalog_sha256':catalog_hash,
                    'passed':True,'asserted':actual,'restart_replay':True,
                    'witness_code_hex':case.code.hex(),'outcome':'executed' if state['status']==3 else
                        'dependency' if state['status']==6 else 'fault',
                    'status':state['status'],'fault':state['fault'],'retired':state['retired'],
                    'witnesses':original_packet['witnesses']})
    expect(source_fingerprint(),source_before,'source files unchanged during run')
    expect(sha256_file(args.qemu),binary_hash,'runtime binary unchanged during run')
    with args.output.open('x',encoding='utf-8') as stream:json.dump(receipt,stream,indent=2);stream.write('\n')

if __name__=='__main__': main()
