#!/usr/bin/env python3
"""Independent authored OBCD query/branch fixtures; guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from object_context_composition import bind_object_context
from events3_composition import compose_events3,compose_full_snapshot
from scene_composition import read_candidates
from test_object_preposition_native import fixture,capture,logical
from test_native import QMP,expect,sha256_file

def setup(base,name,opcode):
    layout='inventory_incomplete' if name in ('inventory_incomplete','class_inventory_incomplete') else 'local_incomplete' if name in ('local_incomplete','class_local_incomplete') else 'inventory' if name in ('get_inventory','class_inventory') else 'local'
    path,_=fixture(base,layout,0x0b);cat=json.loads(path.read_bytes());raw=bytearray((base/'room.bin').read_bytes())
    raw[70]=1;raw[102]=3
    if name=='remap':raw[108]=0x91
    (base/'room.bin').write_bytes(raw);whole=sha256(raw).hexdigest()
    cat['resource_context']['tables']['room']['rows'][0]['sha256']=whole
    for profile in cat['object_context']['room_sources']:profile['resource_sha256']=whole
    for row in cat['object_context']['rows']:
        src=row['source'];src['resource_sha256']=whole;src['span_sha256']=sha256(raw[src['offset']:src['offset']+src['size']]).hexdigest()
    prefix=bytearray()
    if name in ('get_after_set',):prefix+=bytes.fromhex('0b010003')
    if opcode&0x80:prefix+=bytes.fromhex('1a280100')
    if opcode in (0x5d,0xdd) and name not in ('class_wide_mask','class_negative_mask'):prefix+=bytes.fromhex('1a290100')
    if name=='class_wide_mask':prefix+=bytes.fromhex('1a290101')
    if name=='class_negative_mask':prefix+=bytes.fromhex('1a29ffff')
    if opcode in (0x6c,0xec):
        obj=bytes((40,)) if opcode&0x80 else bytes((2 if name=='get_absent' else 1,0))
        body=bytes((opcode,50))+obj+bytes((0,));conditional=False
    else:
        obj=bytes((40,)) if opcode&0x80 else bytes((2 if name=='class_absent' else 1,0))
        mask=bytes((41,)) if opcode&0x40 else bytes((2 if name in ('class_local','class_inventory') else 4 if name=='class_false' else 1,))
        # False/missing jumps over first MOVE and its unconditional skip to the second MOVE.
        body=bytes((opcode,))+obj+mask+bytes.fromhex('07001a3201001804001a32020000');conditional=True
    if name=='remap':cat['cutscene_exit_key']=50
    code=bytes(prefix)+body;cat['code_size']=len(code);cat['code_sha256']=sha256(code).hexdigest();path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    return path,code,len(prefix),conditional

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);results=[]
    cases=[('get_local',0x6c),('get_local',0xec),('get_inventory',0x6c),('get_after_set',0x6c),('get_absent',0x6c),('remap',0x6c),
           ('class_true',0x1d),('class_true',0x5d),('class_true',0x9d),('class_true',0xdd),('class_false',0x1d),
           ('class_local',0x1d),('class_inventory',0x1d),('class_absent',0x1d),('class_wide_mask',0x5d),('class_negative_mask',0x5d),
           ('local_incomplete',0x6c),('inventory_incomplete',0x6c),('class_local_incomplete',0x1d),('class_inventory_incomplete',0x1d)]
    for name,opcode in cases:
        baseline=None
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-object-query-') as tmp:
                path,code,query_pc,conditional=setup(Path(tmp),name,opcode)
                with QMP(args.qemu,2,code,30,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    _,bank,before=capture(q,path,code);graph=read_candidates(q,bank)
                    node=next(n for n in graph['nodes'] if n['source']['pc']==query_pc);instruction=node['instruction']
                    expect((instruction['effect_domains'],instruction['effect_access']),(['object','resource'] if conditional else ['object','resource','variable'],'read' if conditional else 'write'),'CPU object/resource metadata')
                    details=[{'domain':'object','access':'read','condition':'object_found'},
                        {'domain':'resource','access':'read','condition':'obcd_copy','target_operand':0 if conditional else 1}]
                    if not conditional:details.append({'domain':'variable','access':'write','condition':'query_result','target_operand':0})
                    expect(instruction['effect_details'],details,'CPU conditional source details')
                    if not conditional:expect(instruction['subject_operand'],1,'preposition getter subject')
                    if conditional:
                        # Native successor metadata is the authority for both potential branches.
                        successors=instruction['successors'];assert {'true','false'}<={x['kind'] for x in successors}
                        fall=instruction['next'];branch=fall+7
                        expect({x['pc'] for x in successors if x['kind'] in ('true','false')},{fall,branch},'CPU branch successors')
                        graph_pcs={n['source']['pc'] for n in graph['nodes']}
                        assert fall in graph_pcs and branch in graph_pcs
                    q.run();state,bank,after=capture(q,path,code);negative=name in ('local_incomplete','inventory_incomplete','class_local_incomplete','class_inventory_incomplete')
                    expect(state['status'],6 if negative else 3,'terminal status');expect(state['fault'],0,'no fault')
                    if negative:
                        expect((state['pc'],state['retired'],state['blocked_reason'],state['pending_actor_needs']),
                               (query_pc,query_pc//4,'object_context_required',0),'nonretiring context dependency')
                        expect(logical(after),logical(before),'dependency preserves object context')
                    else:
                        expect(state['pc'],len(code),'normal stop')
                        branches_false=('class_false','class_inventory','class_absent','class_wide_mask','class_negative_mask')
                        expected_retired=query_pc//4+(3 if name in branches_false else 4) if conditional else query_pc//4+2
                        expect(state['retired'],expected_retired,'exact retired count')
                        if name=='get_after_set':expect(state['vars'][50],3,'getter sees current mutated OBCD')
                        elif name=='get_inventory':expect(state['vars'][50],3,'first inventory copy preposition')
                        elif name=='get_absent':expect(state['vars'][50],255,'absent object preposition')
                        elif name=='remap':expect(state['vars'][50],27,'getter uses writeVar remapping')
                        elif name.startswith('get'):expect(state['vars'][50],2,'highest local copy preposition')
                        else:
                            want=2 if name in ('class_false','class_inventory','class_absent','class_wide_mask','class_negative_mask') else 1
                            expect(state['vars'][50],want,'actual class branch')
                    expect(after['journal']['observation']['exhausted'],False,'no observer exhaustion');expect(after['journal']['observation']['dropped'],[0,0],'no observer loss')
                    disasm=[r for r in after['journal']['witnesses'] if r['channel']==0]
                    expect(len(disasm),state['retired'] if mask&1 else 0,'exact retirement records')
                    if mask&1 and not negative:
                        witness=next(r for r in disasm if r['pc']==query_pc)
                        if conditional:
                            expect(witness['branch_taken'],name in ('class_false','class_inventory','class_absent','class_wide_mask','class_negative_mask'),'actual class branch witness')
                            pcs={r['pc'] for r in disasm}
                            expect((fall in pcs,branch in pcs),(name not in branches_false,name in branches_false),'only actual branch executes')
                            if name in ('class_wide_mask','class_negative_mask'):
                                wide=257 if name=='class_wide_mask' else -1
                                expect((state['vars'][41],witness['resolved_signed'][1]),(wide,wide),'full-width class mask')
                        else:
                            expect(witness['has_destination'],True,'getter typed destination')
                            expect((witness['destination'],witness['destination_after']),(50,state['vars'][50]),'getter write witness')
                    snap=logical(after)
                    if baseline is None:baseline=snap
                    else:expect(snap,baseline,'mask-invariant snapshot')
                    witnesses=deepcopy(after['journal']['witnesses'])
                    for reset in ('software','system'):
                        if reset=='software':q.set('scumm-restart',True)
                        else:q.reset()
                        _,_,restored=capture(q,path,code);expect(logical(restored),logical(before),reset+' reset')
                        if reset=='software':q.run()
                results.append({'case':name,'opcode':opcode,'mask':mask,'version':2,'dialect':'classic','code_hex':code.hex(),
                  'code_sha256':sha256(code).hexdigest(),'outcome':'dependency' if negative else 'executed','status':state['status'],
                  'retired':state['retired'],'witnesses':witnesses,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:json.dump({'schema':'fdisbull-object-query-native-1','binary_sha256':binary,'cases':results},out,indent=2);out.write('\n')
if __name__=='__main__':main()
