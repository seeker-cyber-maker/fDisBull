#!/usr/bin/env python3
"""Independent authored preposition fixture; the guest owner executes it."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_full_snapshot,compose_events3,SceneInputError
from object_context_composition import bind_object_context
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file

def put16(buf,offset,value):buf[offset:offset+2]=value.to_bytes(2,'little')
def fixture(base,name,opcode):
    raw=bytearray(160);put16(raw,0,160);raw[20]=2;put16(raw,28,40);put16(raw,30,48);put16(raw,32,64);put16(raw,34,64 if name=='aliases' else 96)
    for off,value in ((64,0x71),(96,0x52)):
        put16(raw,off,16);put16(raw,off+4,1);raw[off+6]=3;raw[off+12]=value
    (base/'room.bin').write_bytes(raw);roomhash=sha256(raw).hexdigest();view=1<<29
    def source(slot,offset):return {'version':2,'dialect':0,'old_bundle':True,'resource_kind':1,'resource_id':2,'view_id':view,'generation':1,
        'source_local_slot':slot,'offset':offset,'size':16,'resource_sha256':roomhash,'span_sha256':sha256(raw[offset:offset+16]).hexdigest()}
    def row(copy,slot,srcslot,offset):return {'object_id':1,'object_kind':0,'copy_kind':copy,'slot':slot,'present':True,'floating':False,'bytes_available':True,'source':source(srcslot,offset)}
    inventory=name in ('inventory','inventory_incomplete');missing=name in ('no_context','nes_direct','nes_variable','nes_bad_var')
    if missing:rows=[];profiles=[];ids=[]
    elif inventory:rows=[row(1,0,1,64),row(1,1,2,96)];ids=[1,1]
    else:rows=[row(0,1,1,64),row(0,2,2,64 if name=='aliases' else 96)];ids=[]
    if not missing:profiles=[{'version':2,'dialect':0,'old_bundle':True,'resource_kind':1,'resource_id':2,'view_id':view,'generation':1,
        'resource_sha256':roomhash,'local_slot_count':4,'local_slots_complete':True,'local_slot_occupied':[1,0,0,0]}]
    context={'schema':'fdisbull-scumm-object-context-1','version':2,'dialect':'classic','old_bundle':True,'initial_epoch':1,
             'global_object_count':3,'local_complete':name!='local_incomplete','inventory_complete':name!='inventory_incomplete',
             'inventory_ids':ids,'room_sources':profiles,'rows':rows}
    owner=7 if inventory else 15
    objects=[{'id':i,'kind':'foreground','table_index':i,'owner':owner if i==1 else 0,'state':0} for i in range(3)]
    selector=255 if name=='wrap' else 2 if name in ('inventory','aliases') else 3
    if name=='nes_bad_var':code=bytes((0x8b,255,selector,0))
    elif name=='wide_negative':code=bytes.fromhex('1a28ffff')+bytes((0x8b,40,selector,0))
    elif name=='wide_positive':code=bytes.fromhex('1a28ff7f5a28ff7f5a280300')+bytes((0x8b,40,selector,0))
    elif opcode&0x80:code=bytes.fromhex('1a280100')+bytes((opcode,40,selector,0))
    else:code=bytes((opcode,1,0,selector,0))
    dialect='nes' if name.startswith('nes_') else 'classic'
    tables={k:{'count':3 if k=='room' else 0,'bounds_known':True,'entries_complete':False,'rows':[]} for k in ('costume','room','script','sound')}
    if not missing:tables['room']['rows']=[{'id':2,'backing':'available','size':len(raw),'sha256':roomhash,'path':'room.bin','initial_resident':True,'initial_locked':False}]
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':dialect,'code_sha256':sha256(code).hexdigest(),'code_size':len(code),
         'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[], 'object_table_count':3,'objects':objects,'copy_protection':True,
         'resource_context':{'schema':'fdisbull-scumm-full-resources-1','game':'other','tables':tables,'script_aliases':[]}}
    if name not in ('no_context','nes_direct','nes_variable','nes_bad_var'):cat['object_context']=context
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code

def capture(q,path,code):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state)
    bank,resources=bind_resource_context(catalog_bytes=data,state=state,bank=bank,wrapper=json.loads(q.get('scumm-full-resource-context-json')))
    objects=json.loads(q.get('scumm-full-objects-json'));snap=compose_full_snapshot(code=code,catalog_bytes=data,state=state,objects=objects)
    if 'object_context' in json.loads(data):
        bank,scaffold=bind_object_context(catalog_bytes=data,state=state,object_context=json.loads(q.get('scumm-full-object-context-json')),bank=bank,object_snapshot=snap)
    else:scaffold=None
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,{'objects':snap['scaffold']['objects'],'resources':resources['resources'],'context':scaffold,'journal':journal}

def logical(packet):
    ctx=packet['context'];return {'objects':deepcopy(packet['objects']),'resources':deepcopy(packet['resources']),
        'rows':deepcopy(ctx['rows']) if ctx else None,'inventory':deepcopy(ctx['inventory_ids']) if ctx else None}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);results=[]
    cases=[('local',x) for x in (0x0b,0x4b,0x8b,0xcb)]+[(x,0x0b) for x in ('inventory','aliases','wrap','local_incomplete','inventory_incomplete','no_context','wide_negative','wide_positive','nes_direct','nes_bad_var')]+[('nes_variable',0x8b)]
    for name,opcode in cases:
        baseline=None
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-preposition-') as tmp:
                path,code=fixture(Path(tmp),name,opcode)
                with QMP(args.qemu,2,code,20,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    initial,bank,before=capture(q,path,code);graph=read_candidates(q,bank)
                    node=next(n['instruction'] for n in graph['nodes'] if n['instruction']['opcode']==(0x8b if name in ('wide_negative','wide_positive','nes_bad_var') else opcode))
                    if name.startswith('nes_'):
                        expect((node['effect_domains'],node['effect_access'],node['execution_support']),(['none'],'none','implemented'),'NES metadata')
                    else:
                        expect((node['effect_domains'],node['effect_access'],node['effect_details']),(['object','resource'],'write',
                            [{'domain':'object','access':'write','condition':'object_found'},
                             {'domain':'resource','access':'read','condition':'obcd_copy','target_operand':0}]),'Classic metadata')
                        expect(node['execution_support'],'context_required' if name=='no_context' else 'conditional','context metadata')
                    q.run();state,bank,after=capture(q,path,code)
                    negative=name in ('local_incomplete','inventory_incomplete','no_context','nes_bad_var')
                    expected_status=5 if name=='nes_bad_var' else 6 if negative else 3
                    prefix=3 if name=='wide_positive' else 1 if name in ('wide_negative','nes_variable') or opcode&0x80 else 0
                    if name=='nes_bad_var':prefix=0
                    expect((state['status'],state['fault'],state['retired']),(expected_status,5 if name=='nes_bad_var' else 0,prefix if negative else prefix+2),'terminal status and retirement')
                    expect(state['pc'],0 if negative else len(code),'terminal PC')
                    expect(after['journal']['observation']['exhausted'],False,'observer accepted');expect(after['journal']['observation']['dropped'],[0,0],'no observer loss')
                    disasm=[r for r in after['journal']['witnesses'] if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'retirement journal')
                    changes=[r for r in after['journal']['witnesses'] if r['channel']==1 and r.get('change',{}).get('field')==18 and r['change']['domain']=='object']
                    if name in ('local_incomplete','inventory_incomplete','no_context'):
                        expect((state['blocked_reason'],state['pending_actor_needs']),('object_context_required',0),'object-only dependency')
                    if name in ('wide_negative','wide_positive'):
                        wide=-1 if name=='wide_negative' else 65537
                        expect(state['vars'][40],wide,'full signed variable value')
                        if mask&1:
                            operand=next(r for r in disasm if r['opcode']==0x8b)
                            expect(operand['resolved_signed'][0],wide,'full-width observed object operand')
                    if negative or name.startswith('nes_') or name.startswith('wide_'):
                        expect(logical(after),logical(before),'non-mutating path');expect(changes,[],'no object effect')
                    else:
                        rows=after['context']['rows'];by_slot={(r['copy_kind'],r['slot']):r for r in rows}
                        expected=0xf2 if name=='wrap' else 0x72
                        if name=='inventory':expect((by_slot[(1,0)]['preposition_byte'],by_slot[(1,1)]['preposition_byte']),(0x51,0x52),'first inventory copy')
                        elif name=='aliases':expect((by_slot[(0,1)]['preposition_byte'],by_slot[(0,2)]['preposition_byte']),(0x51,0x51),'local aliases share bytes')
                        else:expect((by_slot[(0,1)]['preposition_byte'],by_slot[(0,2)]['preposition_byte']),(0x71,expected),'highest local slot')
                        if mask&2:
                            expect(len(changes),1,'one typed change');target=changes[0]['change']['object_target'];selected=(1,0) if name=='inventory' else (0,2)
                            change=changes[0]['change'];rawhash=json.loads(path.read_bytes())['resource_context']['tables']['room']['rows'][0]['sha256']
                            before_byte=0x71 if name in ('inventory','aliases') else 0x52
                            after_byte=0x51 if name in ('inventory','aliases') else expected
                            expect((change['subject'],change['before'],change['after'],change['source_id'],change['source_sha256']),
                                   (1,before_byte,after_byte,1<<29,rawhash),'exact object effect and raw source')
                            expect((target['source_generation'],target['source_version'],target['source_dialect'],target['source_old_bundle']),(1,2,0,1),'exact target profile')
                            expect((target['copy_kind'],target['slot'],target['source_local_slot'],target['source_offset'],target['source_size']),
                                   (*selected,1 if name=='inventory' else 2,64 if name in ('inventory','aliases') else 96,16),'exact mutable target')
                    if after['context'] and after['context']['rows']:
                        changed=json.loads(q.get('scumm-full-object-context-json'));changed['rows'][0]['preposition_byte']^=1
                        packet=compose_full_snapshot(code=code,catalog_bytes=path.read_bytes(),state=state,objects=json.loads(q.get('scumm-full-objects-json')))
                        try:bind_object_context(catalog_bytes=path.read_bytes(),state=state,object_context=changed,bank=bank,object_snapshot=packet)
                        except SceneInputError:pass
                        else:raise AssertionError('modified semantic byte accepted against native digest')
                    snapshot=logical(after)
                    if baseline is None:baseline=snapshot
                    else:expect(snapshot,baseline,'mask invariant current state')
                    witnesses=deepcopy(after['journal']['witnesses'])
                    for reset in ('software','system'):
                        if reset=='software':q.set('scumm-restart',True)
                        else:q.reset()
                        _,_,restored=capture(q,path,code);expect(logical(restored),logical(before),reset+' reset')
                        if reset=='software':q.run()
                results.append({'case':name,'opcode':opcode,'mask':mask,'version':2,'dialect':'nes' if name.startswith('nes_') else 'classic',
                    'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'dependency' if expected_status==6 else 'fault' if expected_status==5 else 'executed',
                    'status':expected_status,'retired':state['retired'],'witnesses':witnesses,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:json.dump({'schema':'fdisbull-object-preposition-native-1','binary_sha256':binary,'cases':results},out,indent=2);out.write('\n')
if __name__=='__main__':main()
