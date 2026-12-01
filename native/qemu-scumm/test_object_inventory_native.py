#!/usr/bin/env python3
"""Authored v1/v2 owner and pickup fixtures; guest launch belongs to Studio."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from camera_composition import compose_camera
from events3_composition import compose_events3,compose_full_snapshot,load_full_view
from object_context_composition import bind_object_context
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_actor_geometry_native import context_rows
from test_native import QMP,expect,sha256_file
from test_object_preposition_native import fixture as object_fixture
from ui_composition import compose_ui

def move(index,value):
    return bytes((0x1a,index))+int(value&0xffff).to_bytes(2,'little')

def set_var_from_var(destination,source):
    return bytes((0x9a,destination,source))

def wide_65537():
    return bytes.fromhex('1a28ff7f5a28ff7f5a280300')

def doubled_from(value,doublings):
    # VAR40 is the scalar and VAR41 points at VAR40 for the native
    # add-indirect instruction. Each expansion remains authored bytecode.
    code=move(40,value)+move(41,40)
    return code+bytes((0xaa,41,40))*doublings

def wide_65536():
    return doubled_from(1,16)

def wide_65536_with_bad_ego():
    return move(0,257)+wide_65536()

def wide_int32_max():
    return doubled_from(32767,16)+bytes.fromhex('5a28ff7f5a28ff7f5a280100')

def room_rehash(base,cat):
    raw=bytearray((base/'room.bin').read_bytes())
    raw[71]=1;raw[73]=1;raw[103]=5;raw[105]=2
    (base/'room.bin').write_bytes(raw)
    digest=sha256(raw).hexdigest()
    cat['resource_context']['tables']['room']['rows'][0]['sha256']=digest
    for profile in cat['object_context']['room_sources']:
        profile['resource_sha256']=digest
    for row in cat['object_context']['rows']:
        src=row['source'];src['resource_sha256']=digest
        src['span_sha256']=sha256(raw[src['offset']:src['offset']+src['size']]).hexdigest()

def copy_inventory_row(row,slot=0):
    new=deepcopy(row);new['copy_kind']=1;new['slot']=slot
    return new

def configure_context(cat,name):
    ctx=cat['object_context']
    if name in ('pickup_absent','pickup_wide_absent','pickup_65536_absent','pickup_int32max_absent'):
        ctx['rows']=[];ctx['room_sources']=[];ctx['inventory_ids']=[]
        return
    if name=='pickup_already_inventory':
        local=deepcopy(ctx['rows'][0])
        inventory=copy_inventory_row(local)
        ctx['rows']=[local,inventory]
        ctx['inventory_ids']=[1,0]
        cat['objects'][1]['owner']=7
        return
    if name in ('pickup_direct','pickup_variable','pickup_mutable_copy','pickup_ego_257','pickup_ego_negative'):
        # addObjectToInventory needs a known free slot; invalid EGO cases reach
        # that later source step only after copying/dirty preflight.
        ctx['inventory_ids']=[0,0]
    if name.startswith('ownerzero_inventory'):
        local=ctx['rows'][0]
        ctx['rows']=[copy_inventory_row(local)]
        ctx['inventory_ids']=[1]
        cat['objects'][1]['owner']=7
        return
    if name.startswith('ownerzero_floating'):
        ctx['rows'][0]['floating']=True
        return
    if name.startswith('pickup_') and name not in ('pickup_direct','pickup_variable','pickup_mutable_copy',
            'pickup_ego_257','pickup_ego_negative','pickup_zero','pickup_negative',
            'pickup_absent','pickup_wide_absent','pickup_already_inventory'):
        return
    # Native room admission requires each live local slot to match the slot
    # replayed from its source directory occurrence. The separate dirty-row
    # versus highest-object selection remains covered by portable tests.

def make_code(name,opcode=None):
    if name.startswith('owner_alias_'):
        alias=int(name.rsplit('_',1)[1],16)
        if alias==0x29:return bytes((alias,1,0,7,0))
        if alias==0x69:return move(40,7)+bytes((alias,1,0,40,0))
        if alias==0xa9:return move(40,1)+bytes((alias,40,7,0))
        if alias==0xe9:return move(40,1)+move(41,7)+bytes((alias,40,41,0))
    if name=='owner_direct_255':return bytes((0x29,1,0,255,0))
    if name in ('owner_bad_negative','owner_bad_256','owner_bad_257'):
        value={'owner_bad_negative':-1,'owner_bad_256':256,'owner_bad_257':257}[name]
        return move(41,value)+bytes((0x69,1,0,41,0))
    if name=='owner_zero':return bytes((0x29,1,0,0,0))
    if name=='owner_id_zero':return bytes.fromhex('2900000700')
    if name=='owner_id_negative':return move(40,-1)+bytes.fromhex('a9280700')
    if name=='ownerzero_inventory_no_ui':return bytes((0x29,1,0,0,0))
    if name=='ownerzero_floating_no_ui':return bytes((0x29,1,0,0,0))
    if name=='pickup_direct':return move(0,7)+bytes((0x50,1,0,0))
    if name=='pickup_variable':return move(40,1)+move(0,7)+bytes((0xd0,40,0))
    if name=='pickup_mutable_copy':return move(0,7)+bytes.fromhex('0b01000450010000')
    if name=='pickup_ego_257':return move(0,257)+bytes.fromhex('50010000')
    if name=='pickup_ego_negative':return move(0,-1)+bytes.fromhex('50010000')
    if name=='pickup_zero':return bytes.fromhex('50000000')
    if name=='pickup_negative':return move(40,-1)+bytes.fromhex('d02800')
    if name=='pickup_absent':return bytes.fromhex('50010000')
    if name=='pickup_literal_no_context':return bytes.fromhex('50010000')
    if name=='pickup_wide_absent':return wide_65537()+bytes.fromhex('d02800')
    if name=='pickup_65536_absent':return wide_65536()+bytes.fromhex('d02800')
    if name=='pickup_65536_bad_ego_absent':return wide_65536_with_bad_ego()+bytes.fromhex('d02800')
    if name=='pickup_int32max_absent':return wide_int32_max()+bytes.fromhex('d02800')
    if name=='pickup_already_inventory':return bytes.fromhex('50010000')
    return None

def setup(base,version,name):
    path,_=object_fixture(base,'aliases' if name=='pickup_mutable_copy' else 'local',0x0b)
    cat=json.loads(path.read_bytes());configure_context(cat,name)
    code=make_code(name)
    if code is None:raise AssertionError('unknown owner/pickup case: '+name)
    if name not in ('pickup_absent','pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent','pickup_already_inventory',
                    'ownerzero_inventory_no_ui','ownerzero_floating_no_ui'):
        room_rehash(base,cat)
    cat['version']=version;cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code)
    cat['object_context']['version']=version
    for row in cat['object_context']['rows']:
        row['source']['version']=version
    for profile in cat['object_context']['room_sources']:
        profile['version']=version
    if name not in ('pickup_absent','pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent','pickup_already_inventory',
                    'ownerzero_inventory_no_ui','pickup_zero','pickup_negative'):
        actor=context_rows();actor['current_room']=2;actor['room_known']=True
        cat['actor_context']=actor
    if name not in ('pickup_absent','pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent','pickup_already_inventory',
                    'ownerzero_inventory_no_ui','ownerzero_floating_no_ui'):
        cat['camera_context']={'current_x':0,'destination_x':0,'screen_start_strip':0,
            'left_trigger':0,'right_trigger':0,'mode':1,'follow_actor':0,'moving_to_actor':0,
            'screen_width':320,'room_width':320,'strip_count':40,'room_id':2,
            'room_generation':1,'room_known':True,'trigger_known':True,'strip_known':True,
            'strip_count_known':True,'snap_scroll':False}
        cat['ui_context']={'classic_hidden_profile':True,'background_needs_redraw':False,
            'strip_count':40,'screen_start_strip':0,'screen_end_strip':39,
            'object_draw_queue_count':3,'object_redraw_count':4,
            'object_strip_redraw_count':5,'mouse_over_box':6,'dirty_strips':[0]*40}
    if name in ('pickup_absent','pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent','pickup_already_inventory',
                'ownerzero_inventory_no_ui'):
        cat.pop('actor_context',None);cat.pop('camera_context',None);cat.pop('ui_context',None)
    if name=='ownerzero_floating_no_ui':
        cat.pop('camera_context',None);cat.pop('ui_context',None)
    if name in ('pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent'):
        cat.pop('object_context',None)
    if name in ('owner_id_zero','owner_id_negative'):
        cat.pop('object_context',None);cat.pop('actor_context',None)
        cat.pop('camera_context',None);cat.pop('ui_context',None)
    if name in ('pickup_zero','pickup_negative'):
        cat.pop('actor_context',None);cat.pop('camera_context',None);cat.pop('ui_context',None)
    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    return path,code

def capture(q,path,code):
    data=path.read_bytes();cat=json.loads(data);state=json.loads(q.get('scumm-full-state-json'))
    bank=load_full_view(code,data,state)
    bank,resource=bind_resource_context(catalog_bytes=data,state=state,
        wrapper=json.loads(q.get('scumm-full-resource-context-json')),bank=bank)
    objects=json.loads(q.get('scumm-full-objects-json'))
    snapshot=compose_full_snapshot(code=code,catalog_bytes=data,state=state,objects=objects)
    context=None
    if 'object_context' in cat:
        bank,context=bind_object_context(catalog_bytes=data,state=state,
            object_context=json.loads(q.get('scumm-full-object-context-json')),bank=bank,
            object_snapshot=snapshot)
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    ui=None
    if 'ui_context' in cat:
        camera=compose_camera(catalog_bytes=data,state=state,
            camera=json.loads(q.get('scumm-full-camera-json')),bank=bank,
            runtime=json.loads(q.get('scumm-runtime-json')))['camera']
        ui=compose_ui(catalog_bytes=data,state=state,ui=json.loads(q.get('scumm-full-ui-json')),
            camera=json.loads(q.get('scumm-full-camera-json')),runtime=json.loads(q.get('scumm-runtime-json')),
            bank=bank)['ui']
    packet={'objects':snapshot['scaffold']['objects'],'resources':resource['resources'],
        'context':context,'journal':journal}
    return state,bank,packet,ui

def logical(state,packet,ui):
    return {'owners_states':[(o['owner'],o['state']) for o in packet['objects']],
        'rows':deepcopy(packet['context']['rows']) if packet['context'] else None,
        'inventory':deepcopy(packet['context']['inventory_ids']) if packet['context'] else None,
        'resources':deepcopy(packet['resources']),
        'ui':None if ui is None else {k:deepcopy(ui[k]) for k in ('mouse_over_box','dirty_strips',
             'background_needs_redraw','object_draw_queue_count','object_redraw_count','object_strip_redraw_count')},
        'vars':deepcopy(state['vars'])}

def target_progress(name):
    if name.startswith('owner_alias_'):
        op=int(name.rsplit('_',1)[1],16)
        return {0x29:(0,0),0x69:(4,1),0xa9:(4,1),0xe9:(8,2)}[op]
    return {
        'owner_direct_255':(0,0),'owner_bad_negative':(4,1),'owner_bad_256':(4,1),
        'owner_bad_257':(4,1),'owner_id_zero':(0,0),'owner_id_negative':(4,1),
        'owner_zero':(0,0),'ownerzero_inventory_no_ui':(0,0),'ownerzero_floating_no_ui':(0,0),
        'pickup_direct':(4,1),'pickup_variable':(8,2),'pickup_mutable_copy':(8,2),
        'pickup_ego_257':(4,1),'pickup_ego_negative':(4,1),'pickup_zero':(0,0),
        'pickup_negative':(4,1),'pickup_absent':(0,0),'pickup_literal_no_context':(0,0),
        'pickup_wide_absent':(12,3),'pickup_65536_absent':(56,18),
        'pickup_65536_bad_ego_absent':(60,19),'pickup_int32max_absent':(68,21),'pickup_already_inventory':(0,0)
    }[name]

def target_opcode(name):
    if name.startswith('owner_alias_'):return int(name.rsplit('_',1)[1],16)
    if name=='owner_id_negative':return 0xa9
    if name.startswith('owner_bad_'):return 0x69
    if name.startswith('owner_') or name.startswith('ownerzero_'):return 0x29
    if name in ('pickup_variable','pickup_negative','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent'):return 0xd0
    return 0x50

def world_only(value):
    return {k:deepcopy(v) for k,v in value.items() if k!='vars'}

def cases():
    return [f'owner_alias_{x:02x}' for x in (0x29,0x69,0xa9,0xe9)]+[
        'owner_direct_255','owner_bad_negative','owner_bad_256','owner_bad_257',
        'owner_id_zero','owner_id_negative',
        'owner_zero','ownerzero_inventory_no_ui','ownerzero_floating_no_ui',
        'pickup_direct','pickup_variable','pickup_mutable_copy','pickup_ego_257','pickup_ego_negative',
        'pickup_zero','pickup_negative','pickup_absent','pickup_literal_no_context','pickup_wide_absent','pickup_65536_absent',
        'pickup_65536_bad_ego_absent','pickup_int32max_absent','pickup_already_inventory']

def expected_owner(name):
    return 255 if name=='owner_direct_255' else 0 if name in ('owner_zero',
        'ownerzero_inventory_no_ui','ownerzero_floating_no_ui') else 7

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(a.qemu);results=[]
    for version in (1,2):
      for name in cases():
       expected_opcode=target_opcode(name)
       baseline=None
       for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-object-inventory-') as tmp:
         path,code=setup(Path(tmp),version,name)
         with QMP(a.qemu,version,code,30,full_catalog=path) as q:
          q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
          before,bank,initial,ui0=capture(q,path,code)
          graph=read_candidates(q,bank)
          graph_node=next(n for n in graph['nodes'] if n['instruction']['opcode']==expected_opcode)
          node=graph_node['instruction']
          if name=='pickup_mutable_copy':
           preposition=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
           expect(preposition['opcode'],0x0b,'preposition mutation precedes pickup')
           expect(graph_node['source']['pc'],8,'pickup opcode follows authored preposition prefix')
          if name in ('pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent'):
           expect(node['execution_support'],'conditional','variable-form pickup may be a full-width no-op without object context')
          elif name=='pickup_absent':
           expect(node['execution_support'],'conditional','complete empty local table may establish absent-object no-op')
          elif name=='pickup_literal_no_context':
           expect(node['execution_support'],'context_required','in-range literal pickup needs object context')
          if name.startswith('owner'):
           expect((node['effect_domains'],node['effect_details']),(['object','ui','resource','script'],
             [{'domain':'object','access':'write','condition':'owner_set','target_operand':0},
              {'domain':'ui','access':'write','condition':'inventory_redraw'},
              {'domain':'resource','access':'write','condition':'owner_zero_cleanup','target_operand':0},
              {'domain':'script','access':'write','condition':'owner_zero_stop_object_script','target_operand':0}]),
              'source-reviewed SETOWNER graph')
          q.run();state,bank,packet,ui=capture(q,path,code)
          invalid=name in ('owner_bad_negative','owner_bad_256','owner_bad_257','pickup_ego_257',
                           'pickup_ego_negative','pickup_zero','pickup_negative','owner_id_zero','owner_id_negative')
          pending=name in ('ownerzero_inventory_no_ui','ownerzero_floating_no_ui','pickup_literal_no_context')
          no_op=name in ('pickup_absent','pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent',
                         'pickup_already_inventory')
          status=state['status'];expect(status,5 if invalid else 6 if pending else 3,'owner/pickup terminal status')
          expect(state['fault'],13 if invalid else 0,'owner/pickup fault')
          target_pc,prefix_retired=target_progress(name)
          expected_terminal=(status,state['fault'],target_pc,prefix_retired) if invalid or pending else (3,0,len(code),prefix_retired+2)
          expect((state['status'],state['fault'],state['pc'],state['retired']),expected_terminal,
            'status, fault, PC and retired count from authored prefix')
          if invalid or pending:
           expect(world_only(logical(state,packet,ui)),world_only(logical(before,initial,ui0)),
             'fault/dependency preserves all owner, state, inventory, copy, resource and UI state')
           expected_vars=deepcopy(before['vars'])
           if name.startswith('owner_bad_'):
            expected_vars[41]={'owner_bad_negative':-1,'owner_bad_256':256,'owner_bad_257':257}[name]
           elif name=='owner_id_negative' or name=='pickup_negative':expected_vars[40]=-1
           elif name=='pickup_ego_257':expected_vars[0]=257
           elif name=='pickup_ego_negative':expected_vars[0]=-1
           expect(state['vars'],expected_vars,'only the authored scalar prefix may run before stop')
          if invalid:
           expect(packet['objects'][1]['owner'],15,'invalid operand atomic owner')
           if ui is not None:expect((ui['dirty_strips'],ui['mouse_over_box'],ui['object_redraw_count']),
             (ui0['dirty_strips'],ui0['mouse_over_box'],ui0['object_redraw_count']),'invalid operand atomic UI')
          elif pending:
           expect(packet['objects'][1]['owner'],7 if name=='ownerzero_inventory_no_ui' else 15,
             'dependency does not change owner')
          elif name.startswith('owner_alias_') or name in ('owner_direct_255','owner_zero'):
           expect(packet['objects'][1]['owner'],expected_owner(name),'actual owner value')
          elif name.startswith('pickup_') and not no_op:
           expect(packet['objects'][1]['owner'],7,'pickup uses full VAR_EGO')
           expect(packet['objects'][1]['state']&0x0a,0x0a,'pickup state bits')
           expect(packet['context']['inventory_ids'][0],1,'inventory insertion')
           if name=='pickup_mutable_copy':
            inv=next(r for r in packet['context']['rows'] if r['copy_kind']==1)
            expect((inv['preposition_byte'],inv['source_local_slot'],inv['source_offset']),(0x91,1,64),
              'copy uses mutated shared raw OBCD alias')
            expect((ui['dirty_strips'][0],ui['dirty_strips'][1],ui['dirty_strips'][2]),
              (0,1,0),'dirty strips use valid first physical slot geometry')
          elif no_op:
           expect(packet['objects'][1]['owner'],15 if name!='pickup_already_inventory' else 7,'pickup no-op owner')
           expect(ui,None,'no-op needs no UI context')
          if name=='pickup_65536_bad_ego_absent':
           expect(state['vars'][0],257,'wide-ID no-op skips invalid EGO validation')
          expect(packet['journal']['observation']['exhausted'],False,'observer accepted')
          expect(packet['journal']['observation']['dropped'],[0,0],'no observer loss')
          rows=packet['journal']['witnesses'];witnesses=deepcopy(rows);disasm=[r for r in rows if r['channel']==0]
          expect(len(disasm),state['retired'] if mask&1 else 0,'retirement journal mask')
          if mask&1 and not invalid and not pending:
           source=next(r for r in disasm if r['opcode']==expected_opcode)
           expect(source['opcode'],expected_opcode,'actual handler alias')
           if name in ('pickup_wide_absent','pickup_65536_absent','pickup_65536_bad_ego_absent','pickup_int32max_absent'):
            expected_value={'pickup_wide_absent':65537,'pickup_65536_absent':65536,'pickup_65536_bad_ego_absent':65536,
                            'pickup_int32max_absent':2147483647}[name]
            expect(source['resolved_signed'][0],expected_value,'full-width absent object operand')
          if mask&2 and name in ('pickup_direct','pickup_variable','pickup_mutable_copy'):
           changes=[r['change'] for r in rows if r['channel']==1]
           domains={(x['domain'],x['field']) for x in changes}
           expect(('object',19) in domains and ('object',20) in domains and ('object',21) in domains and
             ('ui',5) in domains and ('ui',6) in domains and ('ui',7) in domains and
             ('ui',8) in domains and ('ui',9) in domains,True,'typed pickup object/UI SCENE')
           copy=next(x for x in changes if x['domain']=='object' and x['field']==20)
           expect(copy['object_target'],{'copy_kind':1,'slot':0,'source_local_slot':1,
             'source_offset':64,'source_size':16,'source_generation':1,'source_version':version,
             'source_dialect':0,'source_old_bundle':1},'inventory-copy SCENE source')
           dirty=next(x for x in changes if x['domain']=='ui' and x['field']==7)
           expect(dirty['object_target'],{'copy_kind':0,'slot':1,'source_local_slot':1,
             'source_offset':64,'source_size':16,'source_generation':1,'source_version':version,
             'source_dialect':0,'source_old_bundle':1},'dirty-geometry SCENE source')
          current=logical(state,packet,ui)
          if baseline is None:baseline=deepcopy(current)
          else:expect(current,baseline,'observer-mask invariant scene')
          for reset in ('software','system'):
           if reset=='software':q.set('scumm-restart',True)
           else:q.reset()
           restored,_,restored_packet,restored_ui=capture(q,path,code)
           expect((restored['pc'],restored['retired'],restored['status'],restored['fault']),(0,0,0,0),reset+' reset terminal state')
           expect((restored['blocked_reason'],restored['pending_object_needs'],restored['required_object_hooks']),
             ('none',0,0),reset+' clears object dependency receipt')
           expect(logical(restored,restored_packet,restored_ui),logical(before,initial,ui0),reset+' restores owner/pickup')
           q.run();replayed,_,replay_packet,replay_ui=capture(q,path,code)
           expect((replayed['status'],replayed['fault'],replayed['pc'],replayed['retired']),expected_terminal,reset+' replays terminal outcome')
           expect(logical(replayed,replay_packet,replay_ui),current,reset+' replays owner/pickup state')
          results.append({'case':name,'version':version,'dialect':'classic','mask':mask,
             'opcode':expected_opcode,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),
             'expected_terminal':list(expected_terminal),'outcome':'fault' if invalid else 'dependency' if pending else 'executed',
             'semantic_result':'fault' if invalid else 'pending' if pending else 'no_op' if no_op else 'changed',
             'status':status,'fault':state['fault'],'retired':state['retired'],'witnesses':witnesses,'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as out:
     json.dump({'schema':'fdisbull-object-inventory-native-1','binary_sha256':binary,'cases':results},out,indent=2);out.write('\n')

if __name__=='__main__':main()
