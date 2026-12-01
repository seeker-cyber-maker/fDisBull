#!/usr/bin/env python3
"""Authored host tests for strict partial transaction consumption."""
import hashlib
import json
import unittest
from copy import deepcopy
from events3_composition import (compose_events3, compose_full_snapshot, load_full_view,
                                 load_full_scheduler_views, SceneInputError)

class Events3Tests(unittest.TestCase):
    def fixture(self):
        root=b'\x42\x02\x00'; child=b'\x80\x00'; digest=lambda b:hashlib.sha256(b).hexdigest()
        bank={'sources':{('global_script',1):{'code':root,'resource_sha256':'a'*64},
                         ('global_script',2):{'code':child,'resource_sha256':'b'*64}}}
        source={'version':2,'dialect':'classic','kind':1,'id':1,'resource_kind':2,'resource_id':1,
                'resource_sha256':'a'*64,'body_offset':4,'body_size':3,'code_sha256':digest(root)}
        transfer={'has_active':True,'active_kind':1,'active_id':2,'active_hash':digest(child),
                  'active_slot':2,'active_generation':1,'active_pc':0,
                  'active_cpu_status':1,'active_has_slot':True,'active_slot_status':1,'active_runnable':True,
                  'has_caller':True,'caller_kind':1,'caller_id':1,'caller_hash':digest(root),
                  'caller_slot':1,'caller_generation':1,'caller_pc':2}
        row={'sequence':1,'channel':0,'generation':2,'phase':0,'operation_id':1,'retired':1,
             'selected_mask':3,'scene_total':0,'scene_staged':0,'scene_stored':0,'scene_ordinal':0,'scene_truncated':False,
             'source':source,'slot':1,'slot_generation':1,'pc':0,'next_pc':2,'opcode':0x42,
             'bytes':'4202','transfer':transfer}
        journal={'schema':'fdisbull-scumm-events-3','enabled':True,'coverage':'partial','epoch':1,
                 'control_generation':3,'mask':0,'capacity':4,'count':1,'sequence':1,
                 'eligible':[1,0],'stored':[1,0],'dropped':[0,0],'exhausted':False,'records':[row]}
        scene={'checkpoint':{'trace_epoch':1,'control_generation':3,'retired':1},'observation':{'mask':0}}
        return bank,journal,scene
    def test_native_transfer_and_retained_disabled_mask(self):
        bank,journal,scene=self.fixture(); result=compose_events3(bank=bank,journal=journal,scene=scene)
        self.assertEqual(result['witnesses'][0]['transfer']['active_id'],2)
        self.assertEqual(result['witnesses'][0]['transfer']['caller_pc'],2)
        self.assertEqual(result['qualification']['coverage'],'partial')
    def test_rejects_tampered_source_and_wrong_epoch(self):
        for mutate in ('bytes','hash','epoch','dialect'):
            bank,j,s=self.fixture()
            if mutate=='bytes': j['records'][0]['bytes']='4203'
            if mutate=='hash': j['records'][0]['transfer']['active_hash']='0'*64
            if mutate=='epoch': j['epoch']=2
            if mutate=='dialect': j['records'][0]['source']['dialect']='unknown'
            with self.subTest(mutate=mutate), self.assertRaises(SceneInputError): compose_events3(bank=bank,journal=j,scene=s)
    def test_typed_change_and_unknown_fields(self):
        bank,j,s=self.fixture(); row=deepcopy(j['records'][0]); row.update(sequence=2,channel=1)
        row['change']={'domain':'actor','field':1,'subject':1,'value_kind':0,'before':0,'after':4,'source_id':0,
                       'source_sha256':'','before_span':0,'before_size':0,'after_span':0,'after_size':0}
        for record in (row,j['records'][0]):
            record.update(scene_total=1,scene_staged=1,scene_stored=1)
        j['records'].append(row); j.update(count=2,sequence=2,eligible=[1,1],stored=[1,1])
        packet=compose_events3(bank=bank,journal=j,scene=s)
        self.assertEqual(packet['witnesses'][1]['change']['field_name'],'x')
        for field,name in ((14,'target_facing'),(15,'need_redraw'),(16,'ego_positioned'),
                           (17,'anim_repeat'),(18,'speaking'),(19,'walk_dest_x'),
                           (20,'walk_dest_y'),(21,'walk_dest_box'),(22,'walk_dest_dir'),
                           (23,'walk_point3_x'),(24,'walk_current_box'),(25,'palette_entry')):
            row['change'].update(field=field,value_kind=1,before=-2,after=-1)
            with self.subTest(field=field):
                self.assertEqual(compose_events3(bank=bank,journal=j,scene=s)['witnesses'][1]['change']['field_name'],name)
        row['change']['field']=999
        with self.assertRaises(SceneInputError): compose_events3(bank=bank,journal=j,scene=s)
    def test_nonretired_partial_and_group_loss_are_explicit(self):
        bank,j,s=self.fixture(); row=j['records'][0]
        row.update(channel=1,phase=3,retired=0,next_pc=0,scene_total=3,scene_staged=2,
                   scene_stored=1,scene_ordinal=0,scene_truncated=True)
        row['change']={'domain':'room','field':2,'subject':0,'value_kind':0,'before':0,'after':1,
                       'source_id':0,'source_sha256':'','before_span':0,'before_size':0,'after_span':0,'after_size':0}
        j.update(eligible=[0,3],stored=[0,1],dropped=[0,2],sequence=3)
        s['checkpoint']['retired']=0
        packet=compose_events3(bank=bank,journal=j,scene=s)
        self.assertEqual(packet['witnesses'][0]['phase'],3)
        self.assertTrue(packet['witnesses'][0]['scene_truncated'])
        self.assertEqual(packet['observation']['dropped'],[0,2])
        row['channel']=0
        with self.assertRaises(SceneInputError): compose_events3(bank=bank,journal=j,scene=s)

    def test_request_and_completion_same_operation_are_distinct(self):
        bank,j,s=self.fixture(); completion=j['records'][0]
        completion.update(sequence=2,phase=2,selected_mask=1)
        request=deepcopy(completion);request.update(sequence=1,channel=1,phase=1,retired=0,next_pc=0,
                                                     selected_mask=2,scene_total=1,scene_staged=1,
                                                     scene_stored=1,scene_ordinal=0)
        request['change']={'domain':'service','field':1,'subject':1,'value_kind':0,'before':0,'after':9,
                           'source_id':0,'source_sha256':'','before_span':0,'before_size':0,'after_span':0,'after_size':0}
        j.update(records=[request,completion],count=2,sequence=2,eligible=[1,1],stored=[1,1])
        packet=compose_events3(bank=bank,journal=j,scene=s)
        self.assertEqual([r['phase'] for r in packet['witnesses']],[1,2])
        request['channel']=0
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=j,scene=s)

    def test_full_signed_source_and_runtime_decode(self):
        bank,journal,scene=self.fixture(); root=bank['sources'][('global_script',1)]['code']
        digest=hashlib.sha256(root).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                            'code_sha256':digest,'code_size':len(root),'variable_count':8}).encode()
        full={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),
              'sha256':digest,'size':len(root),'version':2,'dialect':'classic','variable_count':8,
              'view_id':1,'epoch':1,'control_generation':3,'retired':1,'pc':2,'status':3,'mask':0}
        view=load_full_view(root,catalog,full); row=journal['records'][0]
        row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0)
        row['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=2,has_caller=False)
        row.update(resolved_signed=[-1],has_destination=True,destination=1,destination_before=0,destination_after=-1,
                   writes=[{'index':1,'before':0,'after':-1}],
                   branch_taken=False,decoded={'op':'move','handler_id':1,'handler':'o2_move','size':2,'next':2,
                   'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[[0,255,1]]})
        self.assertEqual(compose_events3(bank=view,journal=journal,scene=full)['witnesses'][0]['destination_after'],-1)
        row['decoded']['size']=1
        with self.assertRaises(SceneInputError): compose_events3(bank=view,journal=journal,scene=full)

    def test_v0_audio_globals_rejected(self):
        _,journal,_=self.fixture();code=b'\x42\x02\x00';digest=hashlib.sha256(code).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':digest,'code_size':3,'variable_count':64}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),'sha256':digest,'size':3,'version':0,'dialect':'classic','variable_count':64,'view_id':1,'epoch':1,'control_generation':3,'retired':1,'pc':2,'status':3,'mask':0}
        bank=load_full_view(code,catalog,state);row=journal['records'][0]
        row['source'].update(version=0,kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0)
        row['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=2,has_caller=False)
        row.update(channel=1,scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'x','handler_id':1,'handler':'x','size':2,'next':2,'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
        row['change']={'domain':'audio','field':13,'subject':17,'value_kind':1,'before':1,'after':0,'source_id':0,'source_sha256':bank['catalog_sha256'],'before_span':0,'before_size':0,'after_span':0,'after_size':0}
        journal.update(eligible=[0,1],stored=[0,1])
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(field=3,subject=0,before=0,after=1)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'queue_sound')
        row['change'].update(domain='camera',field=1,subject=0,before=-4,after=8)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'current_x')
        for value in (32768,-32769):
            row['change']['after']=value
            with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(after=8,subject=1)
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(field=8,subject=23,before=100,after=160)
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)

    def test_full_name_empty_before_and_source_identity(self):
        _,journal,_=self.fixture();code=b'\x42\x02\x00';digest=hashlib.sha256(code).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                            'code_sha256':digest,'code_size':3,'variable_count':8}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),
               'sha256':digest,'size':3,'version':2,'dialect':'classic','variable_count':8,'view_id':1,
               'epoch':1,'control_generation':3,'retired':1,'pc':2,'status':3,'mask':0}
        bank=load_full_view(code,catalog,state);row=journal['records'][0]
        row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0)
        row['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=2,has_caller=False)
        row.update(channel=1,scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[],has_destination=False,
            destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,
            decoded={'op':'x','handler_id':1,'handler':'x','size':2,'next':2,'branch':0,'conditional':0,
                     'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
        row['change']={'domain':'actor','field':8,'subject':1,'value_kind':2,'before':0,'after':1,
            'source_id':1,'source_sha256':digest,'before_source_id':0,'before_source_sha256':'',
            'after_source_id':1,'after_source_sha256':digest,'before_span':0,'before_size':0,
            'after_span':1,'after_size':2}
        journal.update(eligible=[0,1],stored=[0,1])
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'name_span')
        row['change']['before_source_id']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['before_source_id']=0
        row['change'].update(domain='text',field=7,subject=0,before_content_sha256=hashlib.sha256(bytes(512)).hexdigest(),
            after_content_sha256='c'*64,before_text_slot=0,after_text_slot=1,before_text_slot_generation=0,after_text_slot_generation=1)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'charset')
        row['change']['after_text_slot_generation']=2
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['after_text_slot_generation']=1;row['change']['before_content_sha256']='d'*64
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['resource_context']={(0,7):{'view_id':1<<29,'sha256':'b'*64}}
        row['change']={'domain':'resource','field':5,'subject':7,'value_kind':0,'before':0,'after':1,
            'source_id':1<<29,'source_sha256':'b'*64,'before_span':0,'before_size':0,'after_span':0,'after_size':0}
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'full_resident')
        row['change']['source_id']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['actor_count']=2
        row['change'].update(domain='actor',field=34,subject=256,source_id=1<<29,source_sha256='b'*64,before=0,after=65535)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'limb_current')
        row['change']['subject']=272
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(field=4,subject=1,source_id=0,source_sha256=bank['catalog_sha256'],after=65535)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['after'],65535)
        row['change'].update(field=7,subject=1,source_id=0,source_sha256=bank['catalog_sha256'],before=1,after=0)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'visible')
        row['change']['after']=2
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(field=39,subject=1,source_id=0,source_sha256=bank['catalog_sha256'],before=0,after=255)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'scale_x')
        row['change']['after']=256
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].update(field=41,subject=1,source_id=0,source_sha256=bank['catalog_sha256'],before=0,after=255)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'walkbox')
        row['change']['after']=256
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['object_context_rows']=[{'object_id':1,'copy_kind':0,'slot':3,'source_local_slot':2,'source_offset':10,'source_size':16,
            'source_generation':1,'source_version':2,'source_dialect':0,'source_old_bundle':1,'source_view_id':1<<29,'source_sha256':'b'*64,'bytes_available':True}]
        row['change'].update(domain='object',field=18,subject=1,value_kind=0,source_id=1<<29,source_sha256='b'*64,before=0,after=32,
            object_target={'copy_kind':0,'slot':3,'source_local_slot':2,'source_offset':10,'source_size':16,'source_generation':1,'source_version':2,'source_dialect':0,'source_old_bundle':1})
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'preposition_byte')
        row['change']['object_target']['slot']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['object_target']['slot']=3;row['change']['source_id']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['source_id']=1<<29
        row['change'].update(domain='ui',field=7,subject=2,before=0,after=1)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'dirty_strip')
        row['change']['object_target']['slot']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['object_target']['slot']=3
        bank['object_context_rows'][0]['source_version']=1;row['change']['object_target']['source_version']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['object_context_rows'][0]['source_version']=2;row['change']['object_target']['source_version']=2
        bank['object_context_rows'][0]['source_dialect']=1;row['change']['object_target']['source_dialect']=1
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['object_context_rows'][0]['source_dialect']=0;row['change']['object_target']['source_dialect']=0
        inventory=dict(bank['object_context_rows'][0],copy_kind=1,slot=1)
        bank['object_context_rows'].append(inventory)
        row['change'].update(domain='object',field=19,subject=1,before=0,after=1)
        row['change']['object_target'].update(copy_kind=1,slot=1)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'inventory_id')
        row['change'].update(field=20,after=16,after_source_sha256='c'*64)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'inventory_copy')
        row['change']['after_source_sha256']='invalid'
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change'].pop('object_target')
        row['change']['domain']='actor'
        row['change'].update(field=44,subject=256,value_kind=1,source_id=1<<29,source_sha256='b'*64,before=-128,after=127)
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        bank['version']=0;state['version']=0;row['source']['version']=0
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'v0_repeat_new')
        row['change']['after']=128
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
        row['change']['value_kind']=0
        bank['version']=2;state['version']=2;row['source']['version']=2
        row['change'].update(field=38,subject=1,source_id=0,source_sha256=bank['catalog_sha256'],before=0,after=1)
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'need_bg_reset')
        for bad in ({'subject':2}, {'after':2}, {'source_id':1}):
            saved=row['change'].copy();row['change'].update(bad)
            with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
            row['change']=saved
        row['change']['after']=65535
        row['change'].update(field=25,subject=511,source_id=0,source_sha256=bank['catalog_sha256'])
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'palette_entry')

    def test_full_long_instruction_binds_all_bytes(self):
        _,journal,_=self.fixture();code=b'\x13'+b'A'*600+b'\x00';digest=hashlib.sha256(code).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                            'code_sha256':digest,'code_size':len(code),'variable_count':8}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),
               'sha256':digest,'size':len(code),'version':2,'dialect':'classic','variable_count':8,'view_id':1,
               'epoch':1,'control_generation':3,'retired':1,'pc':len(code),'status':3,'mask':0}
        bank=load_full_view(code,catalog,state);row=journal['records'][0]
        row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,
                             code_sha256=digest,body_offset=0,body_size=len(code))
        row['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=len(code),has_caller=False)
        row.update(pc=0,next_pc=len(code),opcode=code[0],bytes=code.hex(),resolved_signed=[],has_destination=False,
            destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,
            decoded={'op':'name','handler_id':1,'handler':'x','size':len(code),'next':len(code),
                     'branch':0,'conditional':0,'subop':0,'payload_pc':1,'payload_size':601,'args':[]})
        self.assertEqual(len(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['bytes']),2*len(code))
        row['bytes']=code[:-1].hex()+'01'
        with self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)

    def test_full_snapshot_uses_current_object_state_and_digest(self):
        code=b'\x00'; digest=hashlib.sha256(code).hexdigest()
        initial=[{'id':0,'kind':'foreground','table_index':0,'owner':0,'state':0},
                 {'id':1,'kind':'foreground','table_index':1,'owner':7,'state':0}]
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
            'code_sha256':digest,'code_size':1,'variable_count':2,'object_table_count':2,'objects':initial}).encode()
        current=[{'id':0,'kind':'foreground','owner':0,'state':0},
                 {'id':1,'kind':'foreground','owner':7,'state':4}]
        table_hash=hashlib.sha256(bytes([0,0,7,4])).hexdigest()
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),
               'sha256':digest,'size':1,'version':2,'dialect':'classic','variable_count':2,'view_id':1,
               'epoch':4,'control_generation':3,'retired':1,'pc':1,'status':3,'vars':[0,0],
               'object_table_sha256':table_hash,'mask':0}
        objects={'schema':'fdisbull-scumm-full-objects-1','catalog_sha256':state['catalog_sha256'],
                 'count':2,'objects':current,'object_table_sha256':table_hash,
                 **{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id')}}
        out=compose_full_snapshot(code=code,catalog_bytes=catalog,state=state,objects=objects)
        self.assertEqual(out['scaffold']['objects'][1]['state'],4)
        altered=deepcopy(objects); altered['objects'][1]['state']=0
        with self.assertRaises(SceneInputError):compose_full_snapshot(code=code,catalog_bytes=catalog,state=state,objects=altered)

        altered=deepcopy(objects); altered['epoch']+=1
        with self.assertRaises(SceneInputError):compose_full_snapshot(code=code,catalog_bytes=catalog,state=state,objects=altered)
        for key,value in (('version',True),('dialect','unknown'),('variable_count',True),
                          ('size',True),('view_id',0),('view_id',1<<29),('retired',True),('epoch',True)):
            altered=deepcopy(state); altered[key]=value
            with self.subTest(key=key,value=value), self.assertRaises(SceneInputError):
                compose_full_snapshot(code=code,catalog_bytes=catalog,state=altered,objects=objects)
        altered=deepcopy(objects); altered['objects'][1]['id']=True
        with self.assertRaises(SceneInputError):compose_full_snapshot(code=code,catalog_bytes=catalog,state=state,objects=altered)

    def test_maximum_word_range_instruction_extent(self):
        code=bytes.fromhex('a600ff')+bytes(510);digest=hashlib.sha256(code).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                            'code_sha256':digest,'code_size':len(code),'variable_count':256}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':hashlib.sha256(catalog).hexdigest(),
               'sha256':digest,'size':len(code),'version':2,'dialect':'classic','variable_count':256,
               'view_id':1,'epoch':1,'control_generation':3,'retired':1,'pc':len(code),'status':3,'mask':1}
        bank=load_full_view(code,catalog,state); _,journal,_=self.fixture(); row=journal['records'][0]
        row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,
                             body_offset=0,body_size=len(code),code_sha256=digest)
        row['transfer'].update(has_active=True,active_kind=3,active_id=1,active_hash=digest,
                               active_pc=len(code),has_caller=False)
        row.update(pc=0,next_pc=len(code),opcode=code[0],bytes=code.hex(),selected_mask=1,
                   resolved_signed=[0,255],has_destination=False,destination=0,destination_before=0,
                   destination_after=0,branch_taken=False,writes=[],decoded={'op':'range','handler_id':1,
                   'handler':'o2_setVarRange','size':len(code),'next':len(code),'branch':0,'conditional':0,
                   'subop':2,'payload_pc':3,'payload_size':510,'args':[[2,0,1],[0,255,1]]})
        state['mask']=1;journal['mask']=1
        self.assertEqual(len(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['bytes']),1026)

    def test_scheduler_view_bank_binds_children_and_checkpoint(self):
        root=b'\x42\x02\x00'; child=b'\x80\x46\x28\x80\x00'; h=lambda x:hashlib.sha256(x).hexdigest()
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','scheduler':'v2-global-pass',
            'version':2,'dialect':'classic','root_script_id':1,'code_sha256':h(root),'code_size':len(root),
            'variable_count':128,'resources':[{'type':'script','id':2,'size':len(child),'sha256':h(child)}]}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','version':2,'dialect':'classic',
            'catalog_sha256':h(catalog),'sha256':h(root),'size':len(root),'variable_count':128,
            'view_id':1,'active_script_id':1,'active_code_sha256':h(root),'active_size':len(root),'epoch':1,
            'control_generation':2,'retired':0,'pc':0,'status':0}
        resources={'schema':'fdisbull-scumm-full-resources-1','catalog_sha256':h(catalog),
            **{k:state[k] for k in ('view_id','epoch','control_generation','retired','pc')},
            'resources':[{'kind':'script','id':2,'size':len(child),'sha256':h(child),'view_id':2,'resident':False}]}
        table_hash=h((2).to_bytes(4,'little')+(2).to_bytes(4,'little')+b'\x00')
        state['resource_table_sha256']=resources['resource_table_sha256']=table_hash
        state['object_table_sha256']=h(b'');state['vars']=[0]*128
        bank=load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=state,resources=resources,
                                       root_view_id=1,script_bytes={2:child})
        self.assertEqual(bank['script_views'],{1:1,2:2})
        self.assertEqual(bank['sources'][('view',1)]['resource_id'],1)
        self.assertNotEqual(bank['sources'][('view',1)]['code'],bank['sources'][('view',2)]['code'])
        packet=compose_full_snapshot(code=root,catalog_bytes=catalog,state=state,objects=None,bank=bank,resources=resources)
        self.assertFalse(packet['scaffold']['resources'][0]['resident'])
        child_state=deepcopy(state);child_state.update(view_id=2,active_script_id=2,active_code_sha256=h(child),active_size=len(child),pc=4)
        child_resources=deepcopy(resources);child_resources.update(view_id=2,pc=4)
        child_bank=load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=child_state,
            resources=child_resources,root_view_id=1,script_bytes={2:child})
        child_packet=compose_full_snapshot(code=root,catalog_bytes=catalog,state=child_state,objects=None,
                                           bank=child_bank,resources=child_resources)
        self.assertEqual(child_packet['source']['active_code_sha256'],h(child))
        wrong=deepcopy(child_state);wrong['active_script_id']=1
        with self.assertRaises(SceneInputError):
            load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=wrong,resources=child_resources,
                                      root_view_id=1,script_bytes={2:child})
        _,journal,_=self.fixture(); row=journal['records'][0]
        row['source'].update(kind=3,id=2,resource_kind=2,resource_id=2,resource_sha256=h(child),
                             body_offset=0,body_size=len(child),code_sha256=h(child))
        row['transfer'].update(active_kind=3,active_id=2,active_hash=h(child),active_pc=1,has_caller=False)
        row.update(pc=0,next_pc=1,opcode=child[0],bytes=child[:1].hex(),resolved_signed=[],
                   has_destination=False,destination=0,destination_before=0,destination_after=0,branch_taken=False,
                   writes=[],decoded={'op':'yield','handler_id':1,'handler':'o5_breakHere','size':1,'next':1,
                   'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
        journal['epoch']=state['epoch'];journal['control_generation']=state['control_generation'];journal['mask']=0
        row['generation']=state['control_generation'];state['mask']=0;state['retired']=1
        packet=compose_events3(bank=bank,journal=journal,scene=state)
        self.assertEqual(packet['witnesses'][0]['source']['id'],2)
        state['retired']=0
        altered=deepcopy(resources);altered['epoch']+=1
        with self.assertRaises(SceneInputError):
            load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=state,resources=altered,
                                      root_view_id=1,script_bytes={2:child})

        with self.assertRaises(SceneInputError):
            load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=state,resources=resources,
                                      root_view_id=1,script_bytes={2:b'\x81\x00'})
        altered=deepcopy(resources);altered['resources'][0]['resident']=True
        with self.assertRaises(SceneInputError):
            load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=state,resources=altered,
                                      root_view_id=1,script_bytes={2:child})

    def test_camera_frame_is_bound_nonretiring_input(self):
        code=b'\x80\x00';digest=hashlib.sha256(code).hexdigest();cat='b'*64
        bank={'full':True,'version':2,'dialect':'classic','catalog_sha256':cat,'variable_count':64,
              'sources':{('view',1):{'code':code,'resource_sha256':digest,'resource_kind':0,'resource_id':0}}}
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':cat,'version':2,'dialect':'classic',
               'epoch':1,'control_generation':2,'retired':3,'mask':2,'camera_epoch':4,'last_camera_frame_id':17}
        _,journal,_=self.fixture();row=journal['records'][0]
        row.update(channel=1,selected_mask=2,phase=5,operation_id=0,retired=3,tick=17,slot=0,slot_generation=0,
                   pc=1,next_pc=1,camera_frame={'epoch':4,'id':17},scene_total=1,scene_staged=1,scene_stored=1,scene_ordinal=0,scene_truncated=False)
        row.pop('opcode');row.pop('bytes')
        row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0,body_size=len(code),code_sha256=digest)
        row['transfer'].update(has_active=True,active_kind=3,active_id=1,active_hash=digest,active_pc=1,has_caller=False)
        row['change']={'domain':'camera','field':10,'subject':2,'value_kind':1,'before':0,'after':25,'source_id':0,'source_sha256':cat,'before_span':0,'before_size':0,'after_span':0,'after_size':0}
        journal.update(epoch=1,control_generation=2,mask=2,eligible=[0,1],stored=[0,1]);row['generation']=2
        self.assertEqual(compose_events3(bank=bank,journal=journal,scene=state)['witnesses'][0]['change']['field_name'],'position_variable')
        for mutation in ('opcode','channel','epoch','id','subject','domain'):
            bad=deepcopy(journal);r=bad['records'][0]
            if mutation=='opcode':r['opcode']=0
            if mutation=='channel':r['channel']=0
            if mutation=='epoch':r['camera_frame']['epoch']=3
            if mutation=='id':r['camera_frame']['id']=18
            if mutation=='subject':r['change']['subject']=3
            if mutation=='domain':r['change']['domain']='actor'
            with self.subTest(mutation=mutation),self.assertRaises(SceneInputError):compose_events3(bank=bank,journal=bad,scene=state)

    def test_clock_is_source_bound_input_without_instruction(self):
        code=b'\x80\x00';digest=hashlib.sha256(code).hexdigest();cat='b'*64
        bank={'full':True,'scheduler':True,'version':2,'dialect':'classic','catalog_sha256':cat,'variable_count':8,
              'sources':{('view',2):{'code':code,'resource_sha256':digest,'resource_kind':2,'resource_id':9}},
              'resources':{},'script_views':{9:2}}
        state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':cat,'version':2,'dialect':'classic',
               'epoch':1,'control_generation':2,'retired':3,'mask':2,'clock_epoch':4,'last_clock_id':17}
        _,journal,_=self.fixture();row=journal['records'][0]
        row.update(channel=1,selected_mask=2,phase=4,operation_id=0,retired=3,tick=17,slot=2,
                   slot_generation=3,pc=1,next_pc=1,clock_input={'epoch':4,'id':17,'delta':2},
                   scene_total=1,scene_staged=1,scene_stored=1,scene_ordinal=0,scene_truncated=False)
        row.pop('opcode');row.pop('bytes')
        row['source'].update(kind=3,id=2,resource_kind=2,resource_id=9,resource_sha256=digest,
                             body_offset=0,body_size=len(code),code_sha256=digest)
        row['transfer'].update(has_active=True,active_kind=3,active_id=2,active_hash=digest,active_pc=1,has_caller=False)
        row['change']={'domain':'slot','field':6,'subject':2,'value_kind':1,'before':5,'after':3,
                       'source_id':0,'source_sha256':'','before_span':0,'before_size':0,'after_span':0,'after_size':0}
        journal.update(epoch=1,control_generation=2,mask=2,eligible=[0,1],stored=[0,1])
        row['generation']=2
        result=compose_events3(bank=bank,journal=journal,scene=state)
        self.assertEqual(result['witnesses'][0]['change']['field_name'],'delay')
        for change in ('opcode','channel','clock_id','slot','zero_slot','zero_generation','clock_epoch','bad_wake'):
            bad=deepcopy(journal);record=bad['records'][0]
            if change=='opcode':record['opcode']=0
            elif change=='channel':record['channel']=0
            elif change=='clock_id':record['clock_input']['id']=18
            elif change=='slot':record['change']['subject']=3
            elif change=='zero_slot':record['slot']=record['change']['subject']=0
            elif change=='zero_generation':record['slot_generation']=0
            elif change=='clock_epoch':record['clock_input']['epoch']=5
            else:record['change'].update(field=1,value_kind=0,before=1,after=2)
            with self.subTest(change=change),self.assertRaises(SceneInputError):
                compose_events3(bank=bank,journal=bad,scene=state)

if __name__=='__main__': unittest.main()
