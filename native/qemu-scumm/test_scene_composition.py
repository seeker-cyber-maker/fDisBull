#!/usr/bin/env python3
"""Host-only checks for CPU-fact graph acquisition; no guest is launched."""
import hashlib
import json
import unittest
from copy import deepcopy
from scene_composition import read_candidates, SceneInputError

CODE=b'\x11\x22\x33'
HASH=hashlib.sha256(CODE).hexdigest()
BANK={'sources':{('global_script',1):{'code':CODE,'resource_sha256':'a'*64}},
      'manifest_sha256':'b'*64,'receipt_sha256':'c'*64}
SOURCE={'source_kind':'global_script','script_id':1,'code_sha256':HASH,'code_size':3,
        'version':2,'profile':'amiga-v2-multiglobal','manifest_sha256':'b'*64,
        'source_receipt_sha256':'c'*64}

class VM:
    def __init__(self): self.values={}; self.bad=False
    def state(self): return {'pc': 0, 'retired': 0}
    def set(self,k,v): self.values[k]=v
    def get(self,k):
        if k=='scumm-scene-json': return json.dumps({'source':SOURCE})
        if k=='scumm-events-json': return json.dumps({'records':[]})
        pc=self.values['scumm-source-pc']
        edges={0:[{'kind':'true','pc':1,'in_range':True},{'kind':'false','pc':2,'in_range':True}],
               1:[{'kind':'call','pc':None,'in_range':None,'target_kind':'global_script',
                   'target_id':None,'operand':[1,2,1]},
                  {'kind':'assumed_return','pc':2,'in_range':True}],2:[]}[pc]
        row={'pc':pc,'opcode':CODE[pc],'op':'native_fact','fault':0,'size':1,'next':pc+1,
             'args':[[1,2,1]] if pc==1 else [],'bytes':CODE[pc:pc+1].hex(),'successors':deepcopy(edges),
             'effect_domains':['actor'] if pc in (1,2) else ['variable'],'subject_operand':None}
        if self.bad: row['bytes']='ff'
        return json.dumps({'schema':'fdisbull-scumm-source-decode-1','version':2,
             'source':{'kind':'global_script','id':1,'resource_sha256':'a'*64,'body_offset':4,
                       'body_size':3,'code_sha256':HASH},'start_pc':pc,'records':[row]})

class CandidateTests(unittest.TestCase):
    def test_cpu_successors_and_unproven_call(self):
        result=read_candidates(VM(),BANK)
        self.assertEqual([x['source']['pc'] for x in result['nodes']],[0,1,2])
        self.assertEqual([x['kind'] for x in result['edges']],['true','false','call','assumed_return'])
        self.assertEqual(result['scene_candidates'][0]['anchor']['pc'],1)
        self.assertEqual(result['scene_candidates'][0]['effect_access'],'unknown')
        paths={c['anchor']['pc']:c['one_structural_route_conditions'] for c in result['scene_candidates']}
        self.assertEqual(paths[1][0]['edge'],'true')
        self.assertEqual(paths[2][0]['edge'],'false')
        self.assertFalse(result['qualification']['local_decode_complete'])
        self.assertFalse(result['qualification']['execution_observed'])
    def test_candidate_preserves_cpu_access(self):
        class AccessVM(VM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);page['records'][0]['effect_access']='read'
                return json.dumps(page)
        result=read_candidates(AccessVM(),BANK)
        self.assertTrue(all(row['effect_access']=='read' for row in result['scene_candidates']))
        class DetailsVM(AccessVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['effect_domains']==['actor']:
                    row['effect_details']=[{'domain':'actor','access':'write','condition':'actor_valid'}]
                return json.dumps(page)
        result=read_candidates(DetailsVM(),BANK)
        self.assertTrue(all(c['effect_details']==[{'domain':'actor','access':'write','condition':'actor_valid'}]
                            for c in result['scene_candidates']))
        class TargetVM(DetailsVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['pc']==1:row['effect_details'][0]['target_operand']=0
                return json.dumps(page)
        result=read_candidates(TargetVM(),BANK)
        self.assertEqual(result['scene_candidates'][0]['effect_details'][0]['target_operand'],0)
        class MovingCostumeVM(TargetVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['pc']==1:
                    row['effect_domains'].append('resource')
                    row['effect_details'].append({'domain':'resource','access':'read_write','condition':'moving_old_costume','target_operand':None})
                return json.dumps(page)
        result=read_candidates(MovingCostumeVM(),BANK)
        self.assertEqual(result['scene_candidates'][0]['effect_details'][-1],
                         {'domain':'resource','access':'read_write','condition':'moving_old_costume','target_operand':None})
        class AudioVM(TargetVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['pc']==1:
                    row['effect_domains']=['audio']
                    row['effect_details']=[{'domain':'audio','access':'write','condition':'queue_admitted'}]
                return json.dumps(page)
        result=read_candidates(AudioVM(),BANK)
        self.assertEqual(result['scene_candidates'][0]['effect_details'],[{'domain':'audio','access':'write','condition':'queue_admitted'}])
        class UIVM(TargetVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['pc']==1:
                    row['effect_domains']=['ui']
                    row['effect_details']=[{'domain':'ui','access':'write','condition':'inventory_script_ex'}]
                return json.dumps(page)
        result=read_candidates(UIVM(),BANK)
        self.assertEqual(result['scene_candidates'][0]['effect_domains'],['ui'])
        class BadTargetVM(TargetVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);row=page['records'][0]
                if row['pc']==1:row['effect_details'][0]['target_operand']=1
                return json.dumps(page)
        with self.assertRaises(SceneInputError):read_candidates(BadTargetVM(),BANK)
        class NoEffectVM(AccessVM):
            def get(self,k):
                result=super().get(k)
                if k in ('scumm-scene-json','scumm-events-json'):return result
                page=json.loads(result);page['records'][0]['effect_access']='none';return json.dumps(page)
        self.assertTrue(all(row['effect_access']=='none' for row in read_candidates(NoEffectVM(),BANK)['scene_candidates']))
    def test_tampered_decode_fails(self):
        vm=VM(); vm.bad=True
        with self.assertRaises(SceneInputError): read_candidates(vm,BANK)
    def test_budget_preserves_frontier(self):
        result=read_candidates(VM(),BANK,max_nodes=1)
        self.assertEqual(result['frontier'][0]['reason'],'node_budget')

    def test_direct_call_and_same_pc_have_distinct_sources(self):
        class SourceVM(VM):
            def get(self,k):
                if k in ('scumm-scene-json','scumm-events-json'): return super().get(k)
                selected=self.values['scumm-source-id']; pc=self.values['scumm-source-pc']
                page=json.loads(super().get(k)); page['source']['id']=selected
                if selected==1 and pc==1:
                    page['records'][0]['successors'][0].update(target_kind='global_script',target_id=2,operand=[0,2,1])
                    page['records'][0]['args']=[[0,2,1]]
                if selected==2:
                    page['records'][0]['successors']=[]
                return json.dumps(page)
        bank=deepcopy(BANK); bank['sources'][('global_script',2)]=deepcopy(bank['sources'][('global_script',1)])
        result=read_candidates(SourceVM(),bank)
        self.assertIn(('global_script',2,0),[(n['source']['kind'],n['source']['id'],n['source']['pc'])
                                             for n in result['nodes']])
        self.assertIn(('global_script',1,0),[(n['source']['kind'],n['source']['id'],n['source']['pc'])
                                             for n in result['nodes']])
        limited=read_candidates(SourceVM(),bank,max_sources=1)
        self.assertTrue(any(f['reason']=='source_budget' for f in limited['frontier']))

    def test_recursive_call_terminates_without_claiming_return(self):
        class RecursiveVM(VM):
            def get(self,k):
                if k in ('scumm-scene-json','scumm-events-json'): return super().get(k)
                page=json.loads(super().get(k))
                if self.values['scumm-source-pc']==1:
                    page['records'][0]['successors'][0].update(target_kind='global_script',target_id=1,operand=[0,1,1])
                    page['records'][0]['args']=[[0,1,1]]
                return json.dumps(page)
        result=read_candidates(RecursiveVM(),BANK)
        self.assertEqual(len(result['nodes']),3)
        self.assertTrue(any(e['qualification']=='context_return_assumed' for e in result['edges']))

    def test_context_dependent_framing_and_truncated_alternative(self):
        class FrameVM(VM):
            def get(self,k):
                if k in ('scumm-scene-json','scumm-events-json'): return super().get(k)
                page=json.loads(super().get(k))
                if self.values['scumm-source-pc']==0:
                    row=page['records'][0]
                    row.update(size=2,next=2,bytes=CODE[:2].hex(),args=[[1,14,1]],
                        framing='value_dependent',selector_operand=0,
                        frame_alternatives=[{'condition':'selector_is_fc_or_fb','size':2,'next':2,
                                             'fault':0,'in_range':True,'bytes':CODE[:2].hex()},
                                            {'condition':'selector_other','size':4,'next':4,
                                             'fault':2,'in_range':False}],
                        successors=[{'kind':'frame_alternative','condition':'selector_is_fc_or_fb',
                                     'pc':2,'fault':0,'in_range':True},
                                    {'kind':'frame_alternative','condition':'selector_other',
                                     'pc':4,'fault':2,'in_range':False}])
                return json.dumps(page)
        result=read_candidates(FrameVM(),BANK)
        self.assertIn(2,[n['source']['pc'] for n in result['nodes']])
        self.assertEqual([f['reason'] for f in result['frontier']],['context_dependent_framing','framing_fault'])
        self.assertFalse(result['qualification']['local_decode_complete'])
        self.assertEqual(result['scene_candidates'][0]['one_structural_route_conditions'][0]['condition'],
                         'selector_is_fc_or_fb')

    def test_context_short_frame_at_eof_is_not_truncated(self):
        code=CODE[:2]; h=hashlib.sha256(code).hexdigest(); bank=deepcopy(BANK)
        bank['sources'][('global_script',1)]['code']=code
        class EofVM(VM):
            def get(self,k):
                if k=='scumm-scene-json':
                    src=deepcopy(SOURCE); src.update(code_sha256=h,code_size=2)
                    return json.dumps({'source':src})
                if k=='scumm-events-json': return super().get(k)
                return json.dumps({'schema':'fdisbull-scumm-source-decode-1','version':2,
                    'source':{'kind':'global_script','id':1,'resource_sha256':'a'*64,'body_offset':4,
                              'body_size':2,'code_sha256':h},'start_pc':0,'records':[{
                    'pc':0,'opcode':code[0],'op':'native_fact','fault':0,'size':2,'next':2,
                    'bytes':code.hex(),'args':[[1,14,1]],'framing':'value_dependent','selector_operand':0,
                    'effect_domains':['control'],'subject_operand':None,
                    'frame_alternatives':[{'condition':'selector_is_fc_or_fb','size':2,'next':2,
                                           'fault':0,'in_range':False,'bytes':code.hex()},
                                          {'condition':'selector_other','size':4,'next':4,'fault':2,'in_range':False}],
                    'successors':[{'kind':'frame_alternative','condition':'selector_is_fc_or_fb','pc':2,'fault':0,'in_range':False},
                                  {'kind':'frame_alternative','condition':'selector_other','pc':4,'fault':2,'in_range':False}]}]})
        result=read_candidates(EofVM(),bank)
        alternatives=result['frontier'][0]['alternatives']
        self.assertEqual([(x['fault'],x['next']) for x in alternatives],[(0,2),(2,4)])
        self.assertEqual(result['frontier'][1]['reason'],'valid_frame_ends_at_eof')

    def test_full_view_requires_explicit_dialect_and_catalog_identity(self):
        class FullVM(VM):
            def state(self): return {'schema':'fdisbull-scumm-full-state-1','view_id':1,'catalog_sha256':'c'*64}
            def get(self,k):
                if k=='scumm-events3-json': return json.dumps({'records':[]})
                page=json.loads(super().get(k)); page['schema']='fdisbull-scumm-source-decode-2';page['dialect']='classic'
                page['source'].update(kind='view',id=1,resource_sha256=HASH,body_offset=0,
                                      resource_kind=0,resource_id=0,entry_pc=0,object_id=0,entry_id=0)
                return json.dumps(page)
        bank={'full':True,'version':2,'dialect':'classic','catalog_sha256':'c'*64,
              'sources':{('view',1):{'code':CODE,'resource_sha256':HASH}}}
        result=read_candidates(FullVM(),bank)
        self.assertEqual(result['qualification']['dialect_source'],'source-decode-2')
        bank['dialect']='nes'
        with self.assertRaises(SceneInputError):read_candidates(FullVM(),bank)


class ObservationTests(unittest.TestCase):
    def fixture(self, mask):
        from test_processor_scene import raw_fixture, blank_verb
        from scene_composition import compose_observed
        f=raw_fixture(); code=f['code']; h=hashlib.sha256(code).hexdigest()
        scene=f['scene']; scene['schema']='fdisbull-scumm-multiglobal-scene-1'
        scene['source'].update(profile='amiga-v2-multiglobal',script_id=1,manifest_sha256='b'*64,
                               source_receipt_sha256='c'*64)
        scene['verbs']=[blank_verb(i) for i in range(100)]
        for actor in scene['actors']:
            if actor['name']['size']: actor['name'].update(script_id=1,code_sha256=h)
        events=f['events']; events.update(schema='fdisbull-scumm-multiglobal-events-1',source=deepcopy(scene['source']))
        records=[r for r in events['records'] if mask & (1<<r['channel'])]
        for record in records:
            record.update(script_id=1,code_sha256=h,source_kind='global_script')
            for name in ('before_actor','after_actor'):
                if name in record and record[name]['name']['size']:
                    record[name]['name'].update(script_id=1,code_sha256=h)
        for i,row in enumerate(records,1): row['seq']=i
        stored=[sum(row['channel']==c for row in records) for c in (0,1)]
        obs=scene['observation']; obs.update(mask=mask,count=len(records),sequence=len(records),
                                              eligible=stored[:],stored=stored[:],dropped=[0,0])
        events.update(observation=deepcopy(obs),records=records)
        state={k:scene['checkpoint'][k] for k in ('pc','status','fault','fault_opcode','retired')}
        state.update(sha256=h,size=len(code),vars=[0]*256)
        bank={'sources':{('global_script',1):{'code':code,'resource_sha256':'a'*64}},'root_script':1,
              'manifest_sha256':'b'*64,'receipt_sha256':'c'*64,'resources':{}}
        return compose_observed,dict(bank=bank,scene=scene,events=events,state=state,room={},objects={},assumptions={})

    def test_all_masks_preserve_snapshot(self):
        for mask in range(4):
            with self.subTest(mask=mask):
                compose,kwargs=self.fixture(mask); packet=compose(**kwargs)
                self.assertEqual(packet['actors'][1]['x'],10)
                self.assertEqual(packet['qualification']['observation_mask'],mask)
                self.assertFalse(packet['qualification']['history_complete'])

    def test_tampered_actor_witness_fails(self):
        compose,kwargs=self.fixture(3)
        next(r for r in kwargs['events']['records'] if r['kind']=='actor')['bytes']='ff'
        with self.assertRaises(SceneInputError): compose(**kwargs)

    def test_mixed_reset_epoch_is_rejected(self):
        compose,kwargs=self.fixture(3)
        kwargs['events']['epoch']+=1
        with self.assertRaises(SceneInputError): compose(**kwargs)

    def test_disabled_mask_retains_earlier_records(self):
        compose,kwargs=self.fixture(3)
        for mask in (2,1,0):
            kwargs['scene']['observation']['mask']=mask
            kwargs['events']['observation']['mask']=mask
            packet=compose(**kwargs)
            self.assertEqual(packet['observation']['mask'],mask)
            self.assertGreater(len(packet['actions']['native_scene_changes']),0)
            self.assertGreater(len(packet['actions']['native_retirements']),0)

    def test_dropped_record_stays_explicit(self):
        compose,kwargs=self.fixture(3)
        events=kwargs['events']; removed=events['records'].pop(0); channel=removed['channel']
        for obs in (events['observation'],kwargs['scene']['observation']):
            obs['count']-=1; obs['stored'][channel]-=1; obs['dropped'][channel]+=1
        packet=compose(**kwargs)
        self.assertEqual(packet['qualification']['dropped'][channel],1)
        self.assertFalse(packet['qualification']['history_complete'])
        self.assertEqual(packet['scaffold']['actors'][0]['x'],10)

    def test_legacy_v0_v1_v2_snapshots_use_existing_validator(self):
        from test_processor_scene import raw_fixture
        from scene_composition import compose_legacy, load_raw_source
        for version in (0,1,2):
            f=raw_fixture(); f['scene']['source']['version']=version
            f['events']['source']['version']=version
            for page in f['decode_pages']: page['source']['version']=version
            packet=compose_legacy(**f,assumptions={'authored_fixture':True})
            self.assertEqual(packet['source']['version'],version)
            self.assertEqual(packet['scaffold']['actors'][0]['x'],10)
            self.assertEqual(load_raw_source(f['code'],version)['version'],version)

class SourceBankTests(unittest.TestCase):
    def test_raw_version_rejects_boolean(self):
        from scene_composition import load_raw_source
        with self.assertRaises(SceneInputError): load_raw_source(b'\x00',True)

    def test_bank_validation(self):
        import tempfile
        from pathlib import Path
        from scene_composition import load_source_bank
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); receipt=b'authored receipt'; (base/'receipt').write_bytes(receipt)
            code=b'\x00'; script=b'\x05\x00\x00\x00'+code; (base/'script').write_bytes(script)
            row={'type':'script','id':1,'size':len(script),'sha256':hashlib.sha256(script).hexdigest(),'path':'script'}
            good={'schema':'fdisbull-scumm-v2-resources-1','profile':'amiga-v2-isolated',
                  'source_receipt_sha256':hashlib.sha256(receipt).hexdigest(), 'script_id':1,
                  'code_sha256':hashlib.sha256(code).hexdigest(),
                  'counts':{'room':0,'script':2,'costume':0,'sound':0},'resources':[row]}
            def check(manifest):
                path=base/'manifest.json'; path.write_text(json.dumps(manifest))
                return load_source_bank(path,base/'receipt')
            self.assertEqual(check(good)['root_script'],1)
            short=b'\x04\x00\x00\x00'; (base/'empty').write_bytes(short)
            short_hash=hashlib.sha256(short).hexdigest()
            extra=deepcopy(good); extra['counts'].update(script=3,room=1)
            extra['resources'].extend([{'type':'script','id':2,'size':4,'sha256':short_hash,'path':'empty'},
                                       {'type':'room','id':0,'size':4,'sha256':short_hash,'path':'empty'}])
            admitted=check(extra)
            self.assertIn(('script',2),admitted['resources'])
            self.assertIn(('room',0),admitted['resources'])
            self.assertNotIn(('global_script',2),admitted['sources'])
            self.assertNotIn(('room_entry',0),admitted['sources'])
            class EmptySourceVM(VM):
                def get(self,k):
                    if k=='scumm-scene-json':
                        return json.dumps({'source':{'version':2,'profile':'amiga-v2-multiglobal',
                            'code_sha256':hashlib.sha256(code).hexdigest(),'code_size':1,'script_id':1,
                            'manifest_sha256':admitted['manifest_sha256'],
                            'source_receipt_sha256':admitted['receipt_sha256']}})
                    return super().get(k)
            with self.assertRaisesRegex(SceneInputError,'unadmitted selected source'):
                read_candidates(EmptySourceVM(),admitted,source=('global_script',2))
            with self.assertRaisesRegex(SceneInputError,'unadmitted selected source'):
                read_candidates(EmptySourceVM(),admitted,source=('room_entry',0))
            cases=[]
            for change in ({'script_id':True},{'counts':{}}, {'counts':{'room':0,'script':257,'costume':0,'sound':0}},
                           {'resources':[dict(row,type='unknown')]}, {'resources':[dict(row,id=True)]},
                           {'resources':[dict(row,size=True)]},{'resources':[dict(row,size=65536)]},
                           {'resources':[dict(row,path='../script')]}, {'resources':[row]*1025}):
                cases.append({**deepcopy(good),**change})
            for bad in cases:
                with self.subTest(bad=bad):
                    with self.assertRaises(SceneInputError): check(bad)
            malformed=b'\x06\x00\x00\x00\x00'; (base/'script').write_bytes(malformed)
            bad=deepcopy(good); bad['resources'][0]['sha256']=hashlib.sha256(malformed).hexdigest()
            with self.assertRaises(SceneInputError): check(bad)

if __name__=='__main__': unittest.main()
