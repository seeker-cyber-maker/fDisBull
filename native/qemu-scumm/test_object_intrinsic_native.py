#!/usr/bin/env python3
"""Independent authored v1/v2 intrinsic-state oracle; Studio owns launches.

This fixture is intentionally separate from the shared checkout. It borrows
the existing admitted object/resource/actor/camera/UI catalog builders and
composers from --source, then checks the exact candidate named by --qemu.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tempfile

HERE=Path(__file__).resolve().parent
DEFAULT_SOURCE=HERE.parents[2]/'source'

def add_source(path):
    sys.path.insert(0,str(path/'native/qemu-scumm'))

def check_alias_table(source):
    base=source/'native/qemu-scumm/overlay/target/scumm'
    header=(base/'handler_registry.h').read_text()
    included=(base/'handler_registry.inc').read_text()
    def handler_id(name):
        found=re.search(r'^#define SCUMM_HANDLER_'+name+r' (\d+)u$',header,re.M)
        if not found:raise AssertionError('missing canonical handler ID '+name)
        return int(found.group(1))
    block=included.split('const uint16_t scumm_pinned_handler_ids[3][256] = {',1)[1].split('};',1)[0]
    rows=[[int(x) for x in re.findall(r'\d+',row)] for row in re.findall(r'\{([^{}]+)\}',block)]
    assert len(rows)==3 and all(len(row)==256 for row in rows)
    off=handler_id('O2_SETSTATEINTRINSICOFF');on=handler_id('O2_SETSTATEINTRINSICON')
    for version in (1,2):
        assert rows[version][0x47]==rows[version][0xc7]==off
        assert rows[version][0x07]==rows[version][0x87]==on
    return {'version1':{'off':[0x47,0xc7],'on':[0x07,0x87]},
            'version2':{'off':[0x47,0xc7],'on':[0x07,0x87]},
            'handler_ids':{'off':off,'on':on}}

def put16(buf,offset,value): buf[offset:offset+2]=int(value).to_bytes(2,'little')

def code_for(opcode,object_id,variable):
    prefix=bytes.fromhex('1a280100') if variable else b''
    operand=bytes((40,)) if variable else int(object_id).to_bytes(2,'little')
    return prefix+bytes((opcode,))+operand+b'\x00'

def update_room_hashes(base,cat):
    raw=(base/'room.bin').read_bytes();digest=sha256(raw).hexdigest()
    cat['resource_context']['tables']['room']['rows'][0]['sha256']=digest
    context=cat.get('object_context')
    if context:
        for profile in context['room_sources']:
            profile['resource_sha256']=digest
        for row in context['rows']:
            src=row['source'];src['resource_sha256']=digest
            src['span_sha256']=sha256(raw[src['offset']:src['offset']+src['size']]).hexdigest()

def make_catalog(base,source,version,case):
    from test_object_inventory_native import setup as owner_setup
    path,_=owner_setup(base,version,'pickup_mutable_copy')
    cat=json.loads(path.read_bytes())
    cat['camera_context']['room_generation']=0
    if 'actor_geometry' in cat or 'geometry' in cat.get('actor_context',{}):
        raise AssertionError('intrinsic fixture must not declare actor geometry')
    raw=bytearray((base/'room.bin').read_bytes())

    # Preserve the room parser's actual two OBCD directory occurrences and
    # authored initial occupancy, but give duplicate object ID 1 distinct
    # geometries so first-physical slot selection is observable.
    put16(raw,34,96)
    put16(raw,96,16);put16(raw,100,1)
    raw[103]=20;raw[105]=3
    raw[71]=8;raw[73]=6
    if case['geometry']=='zero_width':raw[73]=0
    elif case['geometry']=='outside':raw[71]=50;raw[73]=3
    (base/'room.bin').write_bytes(raw)
    local_rows=sorted((r for r in cat['object_context']['rows'] if r['copy_kind']==0),
                      key=lambda r:r['slot'])
    if len(local_rows)!=2 or [r['slot'] for r in local_rows] != [1,2]:
        raise AssertionError('authored base no longer has the required physical local slots')
    local_rows[1]['source']['offset']=96
    local_rows[1]['source']['source_local_slot']=2
    cat['object_context']['version']=version
    cat['object_context']['global_object_count']=4 if case['object_id']==3 else 3
    for row in cat['object_context']['rows']:
        row['source']['version']=version

    # Object 3 is a real global-table identity with no local OBCD occurrence.
    if case['object_id']==3:
        cat['object_table_count']=4
        cat['object_context']['global_object_count']=4
        cat['objects'].append({'id':3,'kind':'foreground','table_index':3,
                               'owner':0,'state':case['initial_state']})
    if case['object_id'] in (1,):cat['objects'][1]['state']=case['initial_state']
    if case['object_id']==0:cat['objects'][0]['state']=case['initial_state']
    if case['incomplete_local']:
        cat['object_context']['local_complete']=False
    if case['missing_object_context']:
        cat.pop('object_context',None)
    if case.get('table_mode')=='unknown':
        cat.pop('object_table_count',None);cat.pop('objects',None);cat.pop('object_context',None)
    elif case.get('table_mode')=='empty':
        cat['object_table_count']=0;cat['objects']=[];cat.pop('object_context',None)
    if case['initial_background']:
        cat['ui_context']['background_needs_redraw']=True
    if case['initial_dirty']:
        cat['ui_context']['dirty_strips'][case['initial_dirty']]=1
    if case['redraw_wrap']:
        cat['ui_context']['object_redraw_count']=0xffffffff
        cat['ui_context']['object_strip_redraw_count']=0xfffffffd
    if case.get('missing_ui_context'):
        cat.pop('ui_context',None)

    opcode=case['opcode']
    code=code_for(opcode,case['object_id'],case['variable'])
    cat['version']=version
    cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code)
    update_room_hashes(base,cat)
    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    return path,code

def capture(q,source,path,code):
    from events3_composition import load_full_view,compose_full_snapshot,compose_events3
    from resource_context_composition import bind_resource_context
    from object_context_composition import bind_object_context
    from ui_composition import compose_ui
    from camera_composition import compose_camera
    from test_object_owner_getter_native import bind_objects_input
    raw=path.read_bytes();catalog=json.loads(raw)
    state=json.loads(q.get('scumm-full-state-json'))
    bank=load_full_view(code,raw,state)
    bank,resource=bind_resource_context(catalog_bytes=raw,state=state,
        wrapper=json.loads(q.get('scumm-full-resource-context-json')),bank=bank)
    objects_packet=json.loads(q.get('scumm-full-objects-json'))
    objects_input=bind_objects_input(catalog,state,objects_packet)
    snapshot=compose_full_snapshot(code=code,catalog_bytes=raw,state=state,objects=objects_input)
    object_context=None
    if 'object_context' in catalog:
        bank,object_context=bind_object_context(catalog_bytes=raw,state=state,
            object_context=json.loads(q.get('scumm-full-object-context-json')),bank=bank,
            object_snapshot=snapshot)
        objects_packet['context_live']=json.loads(q.get('scumm-full-object-context-json'))
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    ui=None
    if 'ui_context' in catalog:
        camera_raw=json.loads(q.get('scumm-full-camera-json'))
        runtime=json.loads(q.get('scumm-runtime-json'))
        camera=compose_camera(catalog_bytes=raw,state=state,camera=camera_raw,bank=bank,
            runtime=runtime)['camera']
        ui=compose_ui(catalog_bytes=raw,state=state,ui=json.loads(q.get('scumm-full-ui-json')),
            camera=camera_raw,runtime=runtime,bank=bank)['ui']
    packet={'objects':snapshot['scaffold']['objects'],'resources':resource['resources'],
        'context':object_context,'journal':journal}
    packet['object_table_authority']=('omitted' if 'object_table_count' not in catalog else
        'empty' if catalog['object_table_count']==0 else 'rows')
    packet['state_snapshot']=deepcopy(state)
    packet['object_snapshot']=deepcopy(snapshot['scaffold']['objects'])
    packet['resource_snapshot']=deepcopy(resource['resources'])
    packet['context_live']=deepcopy(objects_packet.get('context_live'))
    return state,bank,packet,ui

def logical(state,packet,ui):
    if packet['objects'] is None:
        return {'owners_states':None,'object_table_authority':packet['object_table_authority'],
            'rows':None if packet['context'] is None else deepcopy(packet['context']['rows']),
            'inventory':None if packet['context'] is None else deepcopy(packet['context']['inventory_ids']),
            'resources':deepcopy(packet['resources']),
            'ui':None if ui is None else {k:deepcopy(ui[k]) for k in ('mouse_over_box','dirty_strips',
                'background_needs_redraw','object_draw_queue_count','object_redraw_count',
                'object_strip_redraw_count')},'vars':deepcopy(state['vars'])}
    from test_object_inventory_native import logical as owner_logical
    result=owner_logical(state,packet,ui)
    result['object_table_authority']=packet['object_table_authority']
    return result

def _logical_empty_table_cases():
    """Keep omitted, empty and populated authorities distinct without mutation."""
    base_state={'vars':[0,1]};base_ui=None
    cases=(('omitted',None,None),('empty',[],[]),('rows',[{'owner':7,'state':3}],[(7,3)]))
    for authority,objects,expected in cases:
        packet={'objects':objects,'object_table_authority':authority,'context':None,
                'resources':[],'journal':{}}
        before=deepcopy(packet)
        result=logical(base_state,packet,base_ui)
        if result['owners_states']!=expected or result['object_table_authority']!=authority:
            raise AssertionError('logical snapshot collapsed object-table authority')
        if packet!=before:
            raise AssertionError('logical snapshot mutated its source packet')

def assert_static_graph(q,bank,case):
    from scene_composition import read_candidates
    from test_native import expect
    graph=read_candidates(q,bank)
    pc=4 if case['variable'] else 0
    node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
    expect(node['opcode'],case['opcode'],'canonical intrinsic alias')
    expect(node['effect_access'],'write','intrinsic effect access')
    expect(node['effect_domains'],['object','ui','resource'],'intrinsic potential domains')
    expect(node['effect_details'],[
        {'domain':'object','access':'read_write','condition':'intrinsic_state','target_operand':0},
        {'domain':'ui','access':'write','condition':'object_dirty','target_operand':0},
        {'domain':'resource','access':'read','condition':'local_geometry','target_operand':0}],
        'source-reviewed intrinsic detail roles')
    return graph,node

def cases():
    out=[]
    for opcode,variable,initial in ((0x07,False,0x10),(0x87,True,0x10),
                                    (0x47,False,0x18),(0xc7,True,0x18)):
        out.append(dict(name=f'alias_{opcode:02x}_changed',opcode=opcode,variable=variable,
            object_id=1,initial_state=initial,geometry='duplicate',initial_background=False,
            initial_dirty=10,redraw_wrap=True,incomplete_local=False,missing_object_context=False))
        unchanged=0x18 if opcode in (0x07,0x87) else 0x10
        out.append(dict(name=f'alias_{opcode:02x}_unchanged',opcode=opcode,variable=variable,
            object_id=1,initial_state=unchanged,geometry='duplicate',initial_background=False,
            initial_dirty=0,redraw_wrap=False,incomplete_local=False,missing_object_context=False))
    out.extend([
        dict(name='positive_no_local_match',opcode=0x07,variable=False,object_id=3,
             initial_state=0,geometry='duplicate',initial_background=True,initial_dirty=12,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False),
        dict(name='matched_zero_width',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='zero_width',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False),
        dict(name='matched_outside_view',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='outside',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False),
        dict(name='id_zero_empty_geometry_pending',opcode=0x07,variable=False,object_id=0,
             initial_state=0,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False),
        dict(name='missing_object_context',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=True),
        dict(name='incomplete_local_context',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=True,missing_object_context=False),
        dict(name='missing_ui_context',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False,missing_ui_context=True),
        dict(name='unknown_object_table_precedes_context',opcode=0x07,variable=False,object_id=1,
             initial_state=0x10,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False,table_mode='unknown'),
        dict(name='known_empty_table_is_bad_object',opcode=0x07,variable=False,object_id=1,
             initial_state=0,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False,table_mode='empty'),
        dict(name='out_of_range_fault',opcode=0x07,variable=False,object_id=4,
             initial_state=0,geometry='duplicate',initial_background=False,initial_dirty=0,
             redraw_wrap=False,incomplete_local=False,missing_object_context=False),
    ])
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=DEFAULT_SOURCE)
    p.add_argument('--qemu',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();source=a.source.resolve();add_source(source)
    from test_native import QMP,expect,sha256_file
    from test_full_runtime_native import source_fingerprint
    if a.output.resolve().is_relative_to(source):p.error('receipt must be outside source checkout')
    binary=sha256_file(a.qemu);before_sources=source_fingerprint();results=[]
    aliases=check_alias_table(source)
    for version in (1,2):
      for case in cases():
       case_baseline=None
       for mask in range(4):
        print(f'intrinsic case version={version} case={case["name"]} mask={mask}',flush=True)
        with tempfile.TemporaryDirectory(prefix='scumm-intrinsic-') as tmp:
         path,code=make_catalog(Path(tmp),source,version,case)
         with QMP(a.qemu,version,code,24,full_catalog=path) as q:
          q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
          before,bank,initial,ui_before=capture(q,source,path,code)
          graph,node=assert_static_graph(q,bank,case)
          expect(before['retired'],0,'static scene traversal does not execute')
          q.run();state,bank,after,ui_after=capture(q,source,path,code)
          prefix=1 if case['variable'] else 0
          fault=case['object_id']==4 or case.get('table_mode')=='empty'
          dependency=(case['object_id']==0 or case['missing_object_context'] or
                      case['incomplete_local'] or case.get('missing_ui_context',False) or
                      case.get('table_mode')=='unknown')
          expected_status=5 if fault else 6 if dependency else 3
          expected_fault=13 if fault else 0
          terminal=(expected_status,expected_fault,4 if prefix else 0,prefix) if fault or dependency else (
              3,0,len(code),prefix+2)
          expect((state['status'],state['fault'],state['pc'],state['retired']),terminal,
                 case['name']+' exact terminal prefix')
          if dependency:
              needs={'id_zero_empty_geometry_pending':64,'missing_object_context':16,
                     'incomplete_local_context':16,'missing_ui_context':128,
                     'unknown_object_table_precedes_context':2}[case['name']]
              expect(state['blocked_reason'],'object_intrinsic_context_required',
                     case['name']+' exact intrinsic dependency reason')
              expect(state['pending_intrinsic_needs'],needs,
                     case['name']+' exact typed intrinsic need')
              expect(logical(state,after,ui_after),logical(before,initial,ui_before),
                     case['name']+' dependency is atomic')
          elif fault:
              expect(logical(state,after,ui_after),logical(before,initial,ui_before),
                     'invalid object ID is atomic')
          else:
              target=case['object_id'];old=case['initial_state'];bit_set=case['opcode'] in (0x07,0x87)
              new=(old|8) if bit_set else (old&~8)
              expect(after['objects'][target]['state'],new,'intrinsic object state')
              ui=ui_after
              expect(ui['object_draw_queue_count'],0,'intrinsic clears draw queue')
              expect(ui['object_redraw_count'],(int(ui_before['object_redraw_count'])+1)&0xffffffff,
                     'object redraw counter')
              if target==3:
                  expect(ui['dirty_strips'],ui_before['dirty_strips'],'no-match strip bitmap')
                  expect(ui['object_strip_redraw_count'],ui_before['object_strip_redraw_count'],
                         'no-match strip counter')
                  expect(ui['background_needs_redraw'],case['initial_background'],'no-match background')
              elif case['geometry']=='duplicate':
                  expect(ui['dirty_strips'][8:14],[1]*6,'first physical duplicate geometry')
                  expect(ui['object_strip_redraw_count'],
                         (int(ui_before['object_strip_redraw_count'])+6)&0xffffffff,
                         'visited-strip counter including already dirty strips')
                  expect(ui['background_needs_redraw'],True,'matched slot sets background redraw')
              else:
                  expect(ui['dirty_strips'],ui_before['dirty_strips'],
                         'zero-width or out-of-viewport match visits no strips')
                  expect(ui['object_strip_redraw_count'],ui_before['object_strip_redraw_count'],
                         'zero-width or out-of-viewport match strip counter')
                  expect(ui['background_needs_redraw'],True,
                         'matched slot sets background redraw outside strip visits')
              if mask&1:
                  witnesses=[w for w in after['journal']['witnesses'] if w['channel']==0]
                  expect(len(witnesses),state['retired'],'retirement witness count')
                  target_witness=next(w for w in witnesses if w['opcode']==case['opcode'])
                  expect(target_witness['resolved_signed'][-1],target,'resolved object operand')
          channel0=[w for w in after['journal']['witnesses'] if w['channel']==0]
          channel1=[w for w in after['journal']['witnesses'] if w['channel']==1]
          expect(len(channel0),state['retired'] if mask&1 else 0,'mask-gated retirement records')
          expect(bool(channel1),bool((mask&2) and not fault and not dependency),
                 'mask-gated SCENE records only after successful intrinsic execution')
          observation=after['journal']['observation']
          expect((observation['mask'],observation['dropped'],observation['exhausted']),
                 (mask,[0,0],False),'intrinsic capture loss check')
          expect(observation['stored'],[len(channel0),len(channel1)],'stored channels match witnesses')
          if mask&2 and not fault and not dependency:
              expected_changes=[]
              if new!=old:expected_changes.append(('object',2,target,old,new))
              expected_changes.append(('ui',5,0,ui_before['object_redraw_count'],
                                       (int(ui_before['object_redraw_count'])+1)&0xffffffff))
              matched=target==1
              local=None
              if matched:
                  local=next(r for r in after['context']['rows']
                      if r['copy_kind']==0 and r['object_id']==target and r['slot']==1)
                  x=50 if case['geometry']=='outside' else 8
                  width=0 if case['geometry']=='zero_width' else 3 if case['geometry']=='outside' else 6
                  low=max(x,ui_before['screen_start_strip'])
                  high=min(x+width,ui_before['screen_end_strip']+1)
                  low=min(low,ui_before['screen_end_strip']+1);high=max(low,high)
              else:low=high=0
              strip_counter=int(ui_before['object_strip_redraw_count'])
              for strip in range(low,high):
                  next_counter=(strip_counter+1)&0xffffffff
                  expected_changes.append(('ui',6,0,strip_counter,next_counter));strip_counter=next_counter
                  prior=ui_before['dirty_strips'][strip]
                  if prior!=1:expected_changes.append(('ui',7,strip,prior,1))
              bg_after=1 if matched else int(ui_before['background_needs_redraw'])
              if bg_after!=int(ui_before['background_needs_redraw']):
                  expected_changes.append(('ui',8,0,int(ui_before['background_needs_redraw']),bg_after))
              if ui_before['object_draw_queue_count']!=0:
                  expected_changes.append(('ui',9,0,ui_before['object_draw_queue_count'],0))
              context_before=initial.get('context_live')
              context_after=after.get('context_live')
              expect(type(context_before),dict,'bound pre-state object context')
              expect(type(context_after),dict,'bound post-state object context')
              expected_changes.extend([
                  ('ui',4,0,ui_before['ui_generation'],ui_after['ui_generation']),
                  ('object',21,0,context_before['mutation_generation'],context_after['mutation_generation'])])
              actual_changes=[(w['change']['domain'],w['change']['field'],w['change']['subject'],
                               w['change']['before'],w['change']['after']) for w in channel1]
              expect(actual_changes,expected_changes,'exact source-ordered object/UI SCENE deltas')
              target_changes=[w['change'] for w in channel1 if w['change']['field'] in (6,7,8)]
              if matched:
                  expect(bool(target_changes),bool(low<high or bg_after!=int(ui_before['background_needs_redraw'])),
                         'only matched local geometry can source dirty deltas')
                  for change in target_changes:
                      expect(change['object_target']['slot'],local['slot'],'first physical OBCD target slot')
                      expect(change['object_target']['source_offset'],local['source_offset'],'OBCD source offset')
                      expect(change['object_target']['source_size'],local['source_size'],'OBCD source extent')
                      expect(change['object_target']['source_version'],version,'OBCD profile version')
                      expect(change['object_target']['source_dialect'],0,'OBCD Classic profile')
                      expect(change['object_target']['source_old_bundle'],1,'OBCD old-bundle profile')
                      expect(change['source_id'],local['source_view_id'],'OBCD source view identity')
                      expect(change['source_sha256'],local['source_sha256'],'OBCD source resource hash')
              else:
                  expect(target_changes,[],'no-match has no OBCD dirties')
          actual=logical(state,after,ui_after)
          if case_baseline is None:case_baseline=deepcopy(actual)
          else:expect(actual,case_baseline,case['name']+' mask-invariant state')

          reset_replays=[]
          for reset in ('software','system'):
              if reset=='software':q.set('scumm-restart',True)
              else:q.reset()
              restored,_,packet,ui=capture(q,source,path,code)
              expect((restored['status'],restored['fault'],restored['pc'],restored['retired']),
                     (0,0,0,0),reset+' reset terminal state')
              expect(logical(restored,packet,ui),logical(before,initial,ui_before),reset+' reset restores state')
              q.run();replayed,_,packet,ui=capture(q,source,path,code)
              expect((replayed['status'],replayed['fault'],replayed['pc'],replayed['retired']),terminal,
                     reset+' exact replay terminal')
              expect(logical(replayed,packet,ui),actual,reset+' replays scene state')
              reset_replays.append({'reset':reset,'terminal':list(terminal),
                  'logical_sha256':sha256(json.dumps(logical(replayed,packet,ui),sort_keys=True,
                      separators=(',',':')).encode()).hexdigest()})

          results.append({'case':case['name'],'version':version,'dialect':'classic','mask':mask,
              'opcode':case['opcode'],'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),
              'outcome':'fault' if fault else 'dependency' if dependency else 'executed',
              'semantic_result':'fault' if fault else 'pending' if dependency else
                  ('unchanged' if ((case['initial_state']&8)!=0)==(case['opcode'] in (0x07,0x87)) else 'changed'),
              'terminal':list(terminal),'witnesses':deepcopy(after['journal']['witnesses']),
              'graph':graph,'observation':deepcopy(observation),
              'bound_scene':{'state':deepcopy(state),'objects':deepcopy(after['objects']),
                  'object_context':deepcopy(after['context']),'object_context_live':deepcopy(after.get('context_live')),
                  'resources':deepcopy(after['resources']),'ui':deepcopy(ui_after)},
              'reset_replays':reset_replays,'passed':True})
    expect(source_fingerprint(),before_sources,'source files unchanged during run')
    expect(sha256_file(a.qemu),binary,'runtime binary unchanged')
    with a.output.open('x') as stream:
        json.dump({'schema':'fdisbull-object-intrinsic-native-provisional-1',
                   'binary_sha256':binary,'source_files':before_sources,'aliases':aliases,'cases':results,
                   'qualification':'authored v1/v2 classic old-bundle rooms; actual root retirement witnesses and current bound logical scene are retained; no rendering or original-game inputs'},
                  stream,indent=2);stream.write('\n')

if __name__=='__main__':main()
