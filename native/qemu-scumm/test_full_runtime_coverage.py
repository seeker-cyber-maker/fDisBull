#!/usr/bin/env python3
"""Authored checks for receipt-qualified 768-entry coverage accounting."""
from hashlib import sha256
import json
from copy import deepcopy
import unittest
from full_runtime_coverage import (build_ledger, REFERENCE, TEXT_PRINT_CASES, witness_cases,
    NARRATOR_CODES, NARRATOR_CONTEXTS, NARRATOR_ADMISSIONS, NARRATOR_STANDARD,
    POSITION_CASES, position_program, TEXT_PRINT_CONTROL_CODE,
    ELEVATION_NATIVE_SCHEMA, ELEVATION_BRANCH_SCHEMA, ELEVATION_CASES,
    _elevation_program, ROOM_COLOR_SCHEMA, _room_color_expected,
    _room_color_validate_graph, _room_color_validate_witnesses,
    _room_color_validate_scene, _room_color_owned_digest,
    ROOM_LOAD_SAME_SCHEMA, ROOM_LOAD_BRANCH_SCHEMA, ROOM_LOAD_SAME_CASES,
    ROOM_LOAD_SAME_CATALOG_SHA256, _room_load_expected_state,
    _room_decode_golden,
    _room_load_same_expected, _room_load_same_graph, _room_load_branch_graph,
    _room_load_validate_witnesses, _room_load_validate_scene)
from full_runtime_fixtures import CASES
from full_service_fixtures import RANDOM_CASES

class CoverageTests(unittest.TestCase):
    def room_load_rows(self, expected, version, mask, branch=False, value=1):
        digest=sha256(expected['code']).hexdigest();rows=[]
        if not mask&1:return rows
        for ordinal,(pc,size,opcode,hid,handler) in enumerate(expected['spans'],1):
            taken=False;frontier=pc+size;branch_target=-1;conditional=0
            if branch and pc==4:
                branch_target=15;conditional=1;taken=value==0;frontier=15 if taken else 10
            elif branch and pc==12:
                branch_target=17;taken=True;frontier=17
            oracle=_room_decode_golden()[(version,digest,pc)]
            rows.append({'sequence':ordinal,'channel':0,'selected_mask':mask,'phase':0,
                'retired':ordinal,'operation_id':ordinal,'generation':4,'tick':0,'slot':0,'slot_generation':0,
                'pc':pc,'next_pc':frontier,'opcode':opcode,'bytes':expected['code'][pc:pc+size].hex(),
                'branch_taken':taken,'decoded':{'op':oracle['op'],'args':deepcopy(oracle['args']),
                    'size':size,'next':pc+size,'fault':oracle['fault'],'branch':branch_target,
                    'conditional':conditional,'subop':oracle['subop'],'payload_pc':oracle['payload_pc'],
                    'payload_size':oracle['payload_size'],'handler_id':hid,'handler':handler},
                'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                    'active_slot':0,'active_generation':0,'active_pc':frontier,'active_has_slot':False,
                    'active_slot_status':0,'active_cpu_status':3 if opcode==0 else 1,
                    'active_runnable':opcode!=0,'has_caller':False}})
            rows[-1]['resolved_signed']=({0:[0,value],4:[value,1],10:[2],12:[],17:[]}.get(pc,[])
                if branch else ([expected['target']] if pc==expected.get('load_pc') else
                    {0:[0,2],4:[32767,32767],8:[65534,2]}.get(pc,[])))
        return rows

    def test_room_load_authored_same_room_matrix_and_diagnostics(self):
        self.assertEqual(len(ROOM_LOAD_SAME_CASES),19)
        same=_room_load_same_expected('same0_direct')
        self.assertEqual((same['code'].hex(),same['outcome'],same['status'],same['pc'],same['retired']),
                         ('720000','executed',3,3,2))
        wide=_room_load_same_expected('wide2')
        self.assertEqual((wide['code'].hex(),wide['target'],wide['outcome'],wide['pc'],wide['retired']),
                         ('1a32ff7f5a32ff7f5a320400f23200',65538,'dependency',12,3))
        wrong=_room_load_same_expected('negative')
        self.assertEqual((wrong['target'],wrong['outcome'],wrong['retired']),(-1,'dependency',1))
        bad=_room_load_same_expected('badvar')
        self.assertEqual((bad['code'].hex(),bad['outcome'],bad['fault'],bad['retired']),('f2ff00','fault',5,0))

    def test_room_load_branch_witnesses_bind_selected_frontier(self):
        for value in (0,1):
            code=bytes.fromhex('1a28')+value.to_bytes(2,'little')+bytes.fromhex('4828010005007202180200720300')
            spans=([(0,4,0x1a,95,'o5_move'),(4,6,0x48,89,'o5_isEqual'),
                    (10,2,0x72,94,'o5_loadRoom'),(12,3,0x18,93,'o5_jumpRelative'),
                    (17,1,0,105,'o5_stopObjectCode')] if value else
                   [(0,4,0x1a,95,'o5_move'),(4,6,0x48,89,'o5_isEqual')])
            expected={'code':code,'spans':spans,'outcome':'executed' if value else 'dependency',
                      'redraw_before':0}
            item={'version':1,'mask':1,'value':value,'catalog_sha256':'a'*64,'witnesses':
                  self.room_load_rows(expected,1,1,True,value)}
            digest=sha256(code).hexdigest()
            _room_load_validate_witnesses(item,expected,digest,True)
            if value:
                item['witnesses'][2]['resolved_signed'][0]=3
                with self.assertRaisesRegex(ValueError,'resolved operands'):
                    _room_load_validate_witnesses(item,expected,digest,True)
                item['witnesses'][2]['resolved_signed'][0]=2
                item['witnesses'][3]['next_pc']=10
                item['witnesses'][3]['transfer']['active_pc']=10
                with self.assertRaisesRegex(ValueError,'authored source/frontier'):
                    _room_load_validate_witnesses(item,expected,digest,True)

    def test_room_load_scene_binds_exact_owned_state_and_generation(self):
        expected=_room_load_same_expected('same0_direct');code=expected['code'];digest=sha256(code).hexdigest()
        catalog=ROOM_LOAD_SAME_CATALOG_SHA256[(1,'same0_direct')]
        state=_room_load_expected_state(1)
        room_hash=_room_color_owned_digest(1,2,2,catalog,state)
        actor_fields={'sound':0,'talk_color':0,'speaking':0,'anim_repeat':0,'x':0,'y':0,
            'facing':0,'target_facing':0,'room':0,'moving':0,'costume':0,'visible':False,
            'ignore_turns':False,'need_redraw':False,'generation':0,'walkbox':0,
            'walk_dest_box':0,'walk_current_box':0,'walk_dest_x':0,'walk_dest_y':0,
            'walk_dest_dir':0,'walk_point3_x':0}
        actors=[dict(id=i,**actor_fields) for i in range(3)]
        actors[1]['room']=1;actors[1]['moving']=4
        item={'version':1,'mask':0,'status':3,'retired':2,'pc':3,'catalog_sha256':catalog,
            'witnesses':[],'scene':{'schema':'fdisbull-scumm-room-scene-1',
                'checkpoint':{'epoch':2,'control_generation':4,'retired':2,'pc':3,'status':3,'view_id':1},
                'room':{'schema':'fdisbull-scumm-room-owned-snapshot-1','state':state,
                    'current_room':0,'room_generation':0,'room_owned_sha256':room_hash},
                'actors':actors,'scene_candidates':[{'anchor':{'kind':'view','id':1,
                    'code_sha256':digest,'pc':0}}],
                'observed':{'schema':'fdisbull-scumm-composed-events-3-1','witnesses':[],
                    'observation':{'mask':0,'epoch':2,'control_generation':4,'eligible':[0,0],
                        'stored':[0,0],'dropped':[0,0],'exhausted':False}}}}
        _room_load_validate_scene(item,expected,digest)
        bad=deepcopy(item);bad['scene']['checkpoint']['control_generation']=999
        with self.assertRaisesRegex(ValueError,'frozen authored run'):
            _room_load_validate_scene(bad,expected,digest)
        bad=deepcopy(item);bad['scene']['room']['state']['room_resource']=9
        bad['scene']['room']['room_owned_sha256']=_room_color_owned_digest(1,2,2,catalog,bad['scene']['room']['state'])
        with self.assertRaisesRegex(ValueError,'contradicts same-room'):
            _room_load_validate_scene(bad,expected,digest)
        bad=deepcopy(item);bad['scene']['room']['state']['room_resource']=False
        bad['scene']['room']['room_owned_sha256']=_room_color_owned_digest(1,2,2,catalog,bad['scene']['room']['state'])
        with self.assertRaisesRegex(ValueError,'contradicts same-room'):
            _room_load_validate_scene(bad,expected,digest)
        bad=deepcopy(item);bad['scene']=None
        with self.assertRaisesRegex(ValueError,'lacks required bound'):
            _room_load_validate_scene(bad,expected,digest)

    def test_room_load_graphs_bind_root_node_identity_and_candidates(self):
        expected=_room_load_same_expected('same0_direct');code=expected['code'];digest=sha256(code).hexdigest()
        nodes=[]
        for pc,size,opcode,hid,handler in expected['spans']:
            nodes.append({'source':{'kind':'view','id':1,'code_sha256':digest,'pc':pc},
                'instruction':{'opcode':opcode,'handler_id':hid,'handler':handler,'size':size,
                               'bytes':code[pc:pc+size].hex()}})
        graph={'schema':'fdisbull-scumm-native-candidates-1',
            'source':{'kind':'view','id':1,'resource_sha256':digest,'code_sha256':digest,
                      'body_offset':0,'body_size':len(code)},'nodes':nodes,
            'scene_candidates':[{'anchor':{'kind':'view','id':1,'code_sha256':digest,'pc':0}}]}
        _room_load_same_graph({'graph':graph},expected,digest)
        bad=deepcopy(graph);bad['nodes'][0]['source']['id']=True
        with self.assertRaisesRegex(ValueError,'authored LOADROOM'):
            _room_load_same_graph({'graph':bad},expected,digest)

        branch_code=bytes.fromhex('1a2801004828010005007202180200720300');bd=sha256(branch_code).hexdigest()
        branch_nodes=[]
        for pc,(opcode,size,hid,handler) in {0:(0x1a,4,95,'o5_move'),4:(0x48,6,89,'o5_isEqual'),
                10:(0x72,2,94,'o5_loadRoom'),12:(0x18,3,93,'o5_jumpRelative'),
                15:(0x72,2,94,'o5_loadRoom'),17:(0,1,105,'o5_stopObjectCode')}.items():
            branch_nodes.append({'source':{'kind':'view','id':1,'code_sha256':bd,'pc':pc},
                'instruction':{'opcode':opcode,'size':size,'handler_id':hid,'handler':handler,
                               'bytes':branch_code[pc:pc+size].hex()}})
        bg={'schema':'fdisbull-scumm-native-candidates-1',
            'source':{'kind':'view','id':1,'resource_sha256':bd,'code_sha256':bd,
                      'body_offset':0,'body_size':len(branch_code)},'nodes':branch_nodes,
            'scene_candidates':[{'anchor':{'kind':'view','id':1,'code_sha256':bd,'pc':pc}}
                                for pc in (4,10,15,12)]}
        _room_load_branch_graph({'value':1,'graph':bg},bd)
        bad=deepcopy(bg);bad['nodes'][3]['instruction']['bytes']='180300'
        with self.assertRaisesRegex(ValueError,'branch LOADROOM graph'):
            _room_load_branch_graph({'value':1,'graph':bad},bd)

    def test_room_load_scene_absence_is_limited_to_known_early_dependencies(self):
        expected=_room_load_same_expected('missing_actor')
        item={'scene':None,'witnesses':[],'version':1,'mask':0,'status':6,'retired':0,'pc':0,
              'catalog_sha256':'a'*64}
        _room_load_validate_scene(item,expected,'b'*64)
        expected=_room_load_same_expected('different')
        with self.assertRaisesRegex(ValueError,'lacks required bound scene'):
            _room_load_validate_scene(item,expected,'b'*64)

    def fixtures(self):
        handlers=[{'handler_id':i,'handler':f'h{i}'} for i in range(1,146)]
        rows=[{'version':str(v),'opcode':str(op),'handler_id':str(op%145+1),
               'source_handler':f'h{op%145+1}','table_source':'script.cpp','table_line':'1'}
              for v in range(3) for op in range(256)]
        audit={'schema':'scumm-pinned-opcode-coverage-4','reference_commit':REFERENCE,'rows':rows}
        reg={'schema':'scumm-pinned-handler-registry-1','reference_commit':REFERENCE,'handlers':handlers}
        return audit,reg
    def build(self,a,r,receipts=()):
        return build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),receipts)

    def elevation_receipt(self,schema,binary='a'*64):
        rows=[]
        programs=[]
        if schema==ELEVATION_NATIVE_SCHEMA:
            for version in (1,2):
                programs.extend((version,name,_elevation_program(schema,name)) for name in ELEVATION_CASES)
        else:
            for version in (1,2):
                programs.extend((version,None,_elevation_program(schema,value=value),value)
                                for value in (7,8))
        for program in programs:
            if schema==ELEVATION_NATIVE_SCHEMA:version,name,spec=program;value=None
            else:version,name,spec,value=program
            for mask in (0,1,2,3):
                witnesses=[]
                if mask&1 and spec['outcome']=='executed':
                    for ordinal,(pc,size,opcode,handler_id,handler) in enumerate(spec['spans'],1):
                        if schema==ELEVATION_BRANCH_SCHEMA and pc==3:
                            branch,conditional,taken=16,1,spec['branch_taken']
                        elif schema==ELEVATION_BRANCH_SCHEMA and pc==13:
                            branch,conditional,taken=20,0,True
                        else:branch,conditional,taken=-1,0,False
                        frontier=(branch if branch>=0 and (conditional==0 or taken) else pc+size)
                        digest=sha256(spec['code']).hexdigest()
                        row={'sequence':ordinal,'channel':0,'selected_mask':mask,
                            'phase':0,'retired':ordinal,'generation':1,'slot':0,'slot_generation':0,
                            'pc':pc,'next_pc':frontier,'opcode':opcode,
                            'bytes':spec['code'][pc:pc+size].hex(),'branch_taken':taken,
                            'source':{'version':version,'dialect':'classic','kind':3,'id':1,
                                'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                                'body_size':len(spec['code']),'resource_kind':0,'resource_id':0},
                            'decoded':{'size':size,'next':pc+size,'branch':branch,
                                'conditional':conditional,'handler_id':handler_id,'handler':handler},
                            'transfer':{'has_active':True,'active_kind':3,'active_id':1,
                                'active_hash':digest,'active_slot':0,'active_generation':0,
                                'active_pc':frontier,'active_cpu_status':3 if opcode==0 else 1,
                                'active_has_slot':False,'active_slot_status':0,
                                'active_runnable':opcode!=0,'has_caller':False}}
                        if schema==ELEVATION_BRANCH_SCHEMA and pc==0:
                            row.update({'resolved_signed':[0,1],'has_destination':True,'destination':40,
                                'destination_before':0,'destination_after':value,
                                'writes':[{'index':40,'before':0,'after':value}]})
                        if schema==ELEVATION_BRANCH_SCHEMA and pc==3:
                            row['resolved_signed']=[value,7]
                        witnesses.append(row)
                observation={'mask':mask,'dropped':[0,0],'exhausted':False,
                    'stored':[sum(w['channel']==0 for w in witnesses),
                              sum(w['channel']==1 for w in witnesses)]}
                observation['eligible']=list(observation['stored'])
                if schema==ELEVATION_BRANCH_SCHEMA:
                    elevation=[0,value,0];xy=(11,22) if value==7 else (99,99)
                    candidate_pcs=(0,3,9,16,13)
                else:
                    elevation={'direct_ff':[0,-1,0],'direct_128':[0,-128,0],
                        'unchanged':[0,5,0],'unchanged_redraw':[0,5,0],
                        'variable_value':[0,0,0],'variable_actor':[0,127,0],
                        'both_variable':[0,127,0],'bad_actor_set':[0,5,0],
                        'bad_actor_get':[0,5,0],'bad_actor_set_missing':[0,5,0],
                        'bad_actor_get_missing':[0,5,0],'missing':[0,5,0],
                        'get_initial':[0,1234,0],'get_variable':[0,1234,0],
                        'get_actor0':[-77,5,0]}[name]
                    xy=(0,0);candidate_pcs=(0,3) if name not in ('get_initial','get_variable','get_actor0','bad_actor_get','bad_actor_get_missing','missing') else (0,)
                actors=[{'id':i,'elevation':elevation[i],
                         'x':xy[0] if i==1 else 0,'y':xy[1] if i==1 else 0}
                        for i in range(3)]
                candidates=[{'anchor':{'kind':'view','id':1,
                    'code_sha256':sha256(spec['code']).hexdigest(),'pc':pc}}
                    for pc in candidate_pcs]
                scene={'schema':'fdisbull-scumm-elevation-scene-1','catalog_sha256':'f'*64,
                       'checkpoint':{'epoch':2,'control_generation':1,'view_id':1,
                           'status':spec['status'],'retired':spec['retired'],'pc':spec['pc']},
                       'actors':actors,'scene_candidates':candidates,
                       'observed':{'schema':'fdisbull-scumm-composed-events-3-1',
                           'witnesses':deepcopy(witnesses),'observation':dict(observation,
                               epoch=2,control_generation=1)}}
                if schema==ELEVATION_NATIVE_SCHEMA and name in (
                    'bad_actor_set_missing','bad_actor_get_missing','missing'):
                    scene=None
                case={'version':version,'dialect':'classic','mask':mask,'code_hex':spec['code'].hex(),
                    'code_sha256':sha256(spec['code']).hexdigest(),'outcome':spec['outcome'],
                    'status':spec['status'],'fault':spec['fault'],'retired':spec['retired'],
                    'scene':scene,'witnesses':witnesses,'passed':True}
                if name is not None:case['case']=name
                if value is not None:case['value']=value
                if schema==ELEVATION_NATIVE_SCHEMA:case['elevation']=elevation
                if schema==ELEVATION_NATIVE_SCHEMA:case['pc']=spec['pc']
                rows.append(case)
        return {'schema':schema,'binary_sha256':binary,'cases':rows}

    def elevation_artifacts(self):
        audit,registry=self.fixtures()
        receipts=[self.elevation_receipt(ELEVATION_NATIVE_SCHEMA),
                  self.elevation_receipt(ELEVATION_BRANCH_SCHEMA)]
        mappings={}
        for receipt in receipts:
            for item in receipt['cases']:
                if not item['mask']&1:continue
                for row in item['witnesses']:
                    d=row['decoded']; mappings[(item['version'],row['opcode'])]=(d['handler_id'],d['handler'])
        handlers={ident:name for (_, _),(ident,name) in mappings.items()}
        for handler in registry['handlers']:
            if handler['handler_id'] in handlers:handler['handler']=handlers[handler['handler_id']]
        names={h['handler_id']:h['handler'] for h in registry['handlers']}
        for row in audit['rows']:
            key=(int(row['version']),int(row['opcode']))
            if key in mappings:row['handler_id']=str(mappings[key][0])
            row['source_handler']=names[int(row['handler_id'])]
        return audit,registry,receipts

    def room_color_item(self,mask=3):
        version=1;name='alias';opcode=0x33
        expected=_room_color_expected(version,name,opcode);code=expected['code']
        digest=sha256(code).hexdigest();catalog='c'*64
        events=[(4,0,0,255,'palette_entry'),(4,1,1,10,'palette_entry'),
                (4,2,2,11,'palette_entry'),(5,0,0,1,'full_redraw')]
        witnesses=[]
        def source():
            return {'version':version,'dialect':'classic','kind':3,'id':1,
                'resource_kind':0,'resource_id':0,'resource_sha256':digest,
                'body_offset':0,'body_size':len(code),'code_sha256':digest}
        def transfer(active_pc,opcode):
            return {'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                'active_slot':0,'active_generation':0,'active_pc':active_pc,
                'active_cpu_status':3 if opcode==0 else 1,'active_has_slot':False,
                'active_slot_status':0,'active_runnable':opcode!=0,'has_caller':False}
        def decoded(pc,size,opcode,hid,handler):
            oracle=_room_decode_golden()[(version,digest,pc)]
            return {'op':oracle['op'],'size':size,'next':pc+size,'fault':oracle['fault'],
                'branch':oracle['branch'],'conditional':oracle['conditional'],'subop':oracle['subop'],
                'payload_pc':oracle['payload_pc'],'payload_size':oracle['payload_size'],
                'args':deepcopy(oracle['args']),'handler_id':hid,'handler':handler}
        scene_total=len(events) if mask&2 else 0
        if mask&1:
            for ordinal,(pc,size,op,hid,handler) in enumerate(expected['spans'],1):
                op_scene_total=scene_total if op==opcode else 0
                witnesses.append({'sequence':len(witnesses)+1,'channel':0,'selected_mask':mask,
                    'scene_ordinal':0,'scene_total':op_scene_total,'scene_staged':op_scene_total,
                    'scene_stored':op_scene_total,'scene_truncated':False,'generation':4,
                    'phase':0,'operation_id':ordinal,'retired':ordinal,'tick':0,'source':source(),
                    'slot':0,'slot_generation':0,'pc':pc,'next_pc':pc+size,'opcode':op,
                    'bytes':code[pc:pc+size].hex(),'branch_taken':False,
                    'decoded':decoded(pc,size,op,hid,handler),'transfer':transfer(pc+size,op),
                    'resolved_signed':[10,11,2] if op==opcode else []})
        if mask&2:
            for ordinal,(field,subject,before,after,field_name) in enumerate(events):
                row={'sequence':len(witnesses)+1,'channel':1,'selected_mask':mask,
                    'scene_ordinal':ordinal,'scene_total':len(events),'scene_staged':len(events),
                    'scene_stored':len(events),'scene_truncated':False,'generation':4,
                    'phase':0,'operation_id':1,'retired':1,'tick':0,'source':source(),
                    'slot':0,'slot_generation':0,'pc':0,'next_pc':4,'opcode':0x33,
                    'bytes':code[:4].hex(),'branch_taken':False,'resolved_signed':[10,11,2],
                    'decoded':decoded(0,4,0x33,46,'o2_roomOps'),
                    'transfer':transfer(4,0x33),'change':{'domain':'room','field':field,
                        'subject':subject,'value_kind':0,'before':before,'after':after,
                        'source_id':0,'source_sha256':catalog,'before_source_id':0,
                        'before_source_sha256':'','after_source_id':0,'after_source_sha256':'',
                        'before_span':0,'before_size':0,'after_span':0,'after_size':0,
                        'field_name':field_name}}
                witnesses.append(row)
        if mask==3:
            witnesses=[witnesses[0]]+witnesses[2:]+[witnesses[1]]
        for sequence,row in enumerate(witnesses,1):row['sequence']=sequence
        palette=[255,10,11]+list(range(3,256))
        state={'room_resource':0,'room_object_count':0,'palette_dirty_min':0,
            'palette_dirty_max':0,'palette_changed_counter':0,'entry_offset':0,
            'exit_offset':0,'full_redraw':1,'screen_effect_flag':0,'new_effect':0,
            'switch_effect':0,'switch_effect2':0,'shadow_present':0,
            'room_palette':palette,'shadow_palette':[0]*256,
            'main_top':[65535]+[0]*80,'main_bottom':[0]*81}
        room_hash=_room_color_owned_digest(version,2,2,catalog,state)
        actor_fields={'sound':0,'talk_color':0,'speaking':0,'anim_repeat':0,'x':0,'y':0,
            'facing':0,'target_facing':0,'room':0,'moving':0,'costume':0,'visible':False,
            'ignore_turns':False,'need_redraw':False,'generation':0,'walkbox':0,
            'walk_dest_box':0,'walk_current_box':0,'walk_dest_x':0,'walk_dest_y':0,
            'walk_dest_dir':0,'walk_point3_x':0}
        actors=[dict(id=i,**actor_fields) for i in range(3)]
        actors[1]['room']=1;actors[1]['moving']=4
        graph_nodes=[]
        for pc,size,op,hid,handler in expected['spans']:
            graph_nodes.append({'source':{'kind':'view','id':1,'code_sha256':digest,'pc':pc},
                'instruction':{'pc':pc,'opcode':op,'handler_id':hid,'handler':handler,
                    'size':size,'next':pc+size,'bytes':code[pc:pc+size].hex()}})
        graph={'schema':'fdisbull-scumm-native-candidates-1','source':{'kind':'view','id':1,
            'resource_sha256':digest,'body_offset':0,'body_size':len(code),'code_sha256':digest},
            'nodes':graph_nodes,'scene_candidates':[{'anchor':{'kind':'view','id':1,
                'code_sha256':digest,'pc':0}}]}
        observation={'epoch':2,'control_generation':4,'mask':mask,'capacity':4096,
            'eligible':[sum(r['channel']==ch for r in witnesses) for ch in (0,1)],
            'stored':[sum(r['channel']==ch for r in witnesses) for ch in (0,1)],
            'dropped':[0,0],'exhausted':False}
        scene={'schema':'fdisbull-scumm-room-scene-1',
            'checkpoint':{'epoch':2,'control_generation':4,'retired':2,'pc':5,'status':3,'view_id':1},
            'room':{'schema':'fdisbull-scumm-room-owned-snapshot-1','state':state,
                'current_room':2,'room_generation':0,'room_owned_sha256':room_hash},
            'actors':actors,'scene_candidates':[{'anchor':{'kind':'view','id':1,
                'code_sha256':digest,'pc':0}}],
            'observed':{'schema':'fdisbull-scumm-composed-events-3-1','witnesses':deepcopy(witnesses),
                'observation':observation}}
        item={'version':version,'dialect':'classic','case':name,'opcode':opcode,'mask':mask,
            'code_hex':code.hex(),'code_sha256':digest,'outcome':'executed','status':3,'fault':0,
            'pc':5,'retired':2,'catalog_sha256':catalog,'graph':graph,'scene':scene,
            'witnesses':witnesses,'passed':True}
        return item,expected,digest

    def test_room_color_retirement_and_full_snapshot_binding(self):
        item,expected,digest=self.room_color_item()
        _room_color_validate_graph(item,expected,digest)
        _room_color_validate_witnesses(item,expected,digest)
        _room_color_validate_scene(item,expected,digest,item['witnesses'],{})
        bad=deepcopy(item);bad['witnesses'][0]['next_pc']+=1
        with self.assertRaises(ValueError):_room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);bad['witnesses'][1]['selected_mask']=1
        with self.assertRaises(ValueError):_room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);bad['graph']['nodes'][0]['instruction']['handler_id']+=1
        with self.assertRaises(ValueError):_room_color_validate_graph(bad,expected,digest)
        bad=deepcopy(item);bad['scene']['room']['state']['room_palette'][1]=9
        with self.assertRaises(ValueError):_room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['scene']['scene_candidates'][0]['anchor']['pc']=4
        with self.assertRaises(ValueError):_room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['scene']['observed']['observation']['dropped']=[0,1]
        with self.assertRaises(ValueError):_room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['witnesses'][0]['resolved_signed'][0]=99
        with self.assertRaisesRegex(ValueError,'resolved operands'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);bad['witnesses'][0]['decoded']['args'][0][1]=99
        with self.assertRaisesRegex(ValueError,'canonical decoder output'):
            _room_color_validate_witnesses(bad,expected,digest)
        # The retirement packet omits decoder fault (it has the top-level
        # execution fault instead); if a decoded fault is present, bind it.
        absent_fault=deepcopy(item)
        for row in absent_fault['witnesses']:
            row['decoded'].pop('fault',None)
        _room_color_validate_witnesses(absent_fault,expected,digest)
        bad=deepcopy(item);bad['witnesses'][0]['decoded']['fault']=1
        with self.assertRaisesRegex(ValueError,'canonical decoder output'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);bad['witnesses'][0]['generation']=5
        with self.assertRaisesRegex(ValueError,'generation or tick'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);bad['witnesses'][0]['tick']=123
        with self.assertRaisesRegex(ValueError,'generation or tick'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);channel1=next(w for w in bad['witnesses'] if w['channel']==1)
        channel1['resolved_signed'][0]=99
        with self.assertRaisesRegex(ValueError,'SCENE resolved operands'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);channel1=next(w for w in bad['witnesses'] if w['channel']==1)
        channel1['change']['value_kind']=True
        bad['scene']['observed']['witnesses']=deepcopy(bad['witnesses'])
        with self.assertRaisesRegex(ValueError,'catalog-bound'):
            _room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['witnesses'][1]['change']['before']=123
        bad['scene']['observed']['witnesses']=deepcopy(bad['witnesses'])
        with self.assertRaises(ValueError):
            _room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['witnesses']=[w for w in bad['witnesses'] if w['channel']==0]
        for sequence,row in enumerate(bad['witnesses'],1):row['sequence']=sequence
        bad['scene']['observed']['witnesses']=deepcopy(bad['witnesses'])
        bad['scene']['observed']['observation']['eligible']=[2,0]
        bad['scene']['observed']['observation']['stored']=[2,0]
        with self.assertRaisesRegex(ValueError,'event count'):
            _room_color_validate_witnesses(bad,expected,digest)
        bad=deepcopy(item);room=bad['scene']['room'];room['state']['room_resource']=9
        room['room_owned_sha256']=_room_color_owned_digest(1,2,2,bad['catalog_sha256'],room['state'])
        with self.assertRaisesRegex(ValueError,'full snapshot'):
            _room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['scene']=None;bad['case']='unchanged'
        with self.assertRaisesRegex(ValueError,'lacks its bound'):
            _room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})
        bad=deepcopy(item);bad['scene']['checkpoint']['control_generation']=999
        with self.assertRaisesRegex(ValueError,'frozen authored run'):
            _room_color_validate_scene(bad,expected,digest,bad['witnesses'],{})

    def test_elevation_receipts_credit_only_complete_root_retirements(self):
        audit,registry,receipts=self.elevation_artifacts()
        ledger=build_ledger(json.dumps(audit).encode(),json.dumps(registry).encode(),receipts,
                             binary_sha256='a'*64,witness_only=True)
        summary=ledger['summary']
        self.assertEqual(summary['witness_retirements'],164)
        self.assertEqual(summary['witness_state_tested_contexts'],96)
        self.assertEqual(summary['witness_diagnostic_contexts'],40)
        self.assertEqual(summary['witness_unsupported_contexts'],0)
        self.assertEqual(summary['witness_foreign_source_contexts'],0)
        self.assertEqual(len(ledger['rows']),768)
        def reject(changed,pattern=None):
            with self.subTest(rejection=pattern or 'mutation'),self.assertRaises(ValueError) as caught:
                build_ledger(json.dumps(audit).encode(),json.dumps(registry).encode(),changed,
                             binary_sha256='a'*64,witness_only=True)
            if pattern:self.assertIn(pattern,str(caught.exception))
        bad=deepcopy(receipts);bad[0]['binary_sha256']='b'*64
        reject(bad,'exact binary')
        bad=deepcopy(receipts);bad[0]['cases'].pop()
        reject(bad,'context matrix')
        bad=deepcopy(receipts);bad[0]['cases'].append(deepcopy(bad[0]['cases'][0]))
        reject(bad,'duplicate elevation context')
        bad=deepcopy(receipts);bad[1]['cases'][0]['version']=0
        reject(bad,'profile mismatch')
        # Tamper the first successful setter retirement while retaining the
        # surrounding receipt and code identities.
        def mutate_native(fn):
            bad=deepcopy(receipts);item=next(c for c in bad[0]['cases']
                if c['case']=='direct_ff' and c['version']==1 and c['mask']==1)
            fn(item,item['witnesses'][0])
            reject(bad)
        mutate_native(lambda item,row:row['source'].__setitem__('resource_sha256','0'*64))
        mutate_native(lambda item,row:row.__setitem__('slot',1))
        mutate_native(lambda item,row:row.__setitem__('generation',0))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_hash','0'*64))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_pc',row['next_pc']+1))
        mutate_native(lambda item,row:row.__setitem__('slot',False))
        mutate_native(lambda item,row:row.__setitem__('slot_generation',False))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_id',True))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_slot',False))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_generation',False))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_has_slot',True))
        mutate_native(lambda item,row:row['transfer'].__setitem__('active_slot_status',5))
        mutate_native(lambda item,row:row['transfer'].__setitem__('has_caller',True))
        stop_item=next(c for c in deepcopy(receipts[0])['cases']
            if c['case']=='direct_ff' and c['version']==1 and c['mask']==1)
        bad=deepcopy(receipts);stop_item=next(c for c in bad[0]['cases']
            if c['case']=='direct_ff' and c['version']==1 and c['mask']==1)
        stop=stop_item['witnesses'][-1]
        stop['transfer']['active_cpu_status']=1;stop['transfer']['active_runnable']=True
        reject(bad,'bound root transfer frontier')
        mutate_native(lambda item,row:row.__setitem__('next_pc',row['next_pc']+1))
        mutate_native(lambda item,row:row.__setitem__('bytes','000000'))
        mutate_native(lambda item,row:row.__setitem__('opcode',0))
        mutate_native(lambda item,row:row['decoded'].__setitem__('handler','o2_walkActorTo'))
        mutate_native(lambda item,row:item['witnesses'].pop())
        mutate_native(lambda item,row:item['scene']['observed']['observation'].__setitem__('dropped',[0,1]))
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==8 and c['version']==1 and c['mask']==1)
        branch=next(w for w in item['witnesses'] if w.get('channel')==0 and w['pc']==3)
        branch['branch_taken']=False;branch['next_pc']=9;branch['transfer']['active_pc']=9
        reject(bad,'authored instruction path')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==1)
        jump=next(w for w in item['witnesses'] if w.get('channel')==0 and w['pc']==13)
        jump['decoded']['branch']=10;jump['next_pc']=10;jump['transfer']['active_pc']=10
        item['scene']['observed']['witnesses']=deepcopy(item['witnesses'])
        reject(bad,'authored instruction path')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==1)
        getter=next(w for w in item['witnesses'] if w.get('channel')==0 and w['pc']==0)
        getter['destination_after']=8;getter['writes'][0]['after']=8
        item['scene']['observed']['witnesses']=deepcopy(item['witnesses'])
        reject(bad,'getter result')
        for field,mutate in (
            ('resolved_signed',lambda row:row.__setitem__('resolved_signed',[False,True])),
            ('write_before',lambda row:row['writes'][0].__setitem__('before',False)),
            ('has_destination',lambda row:row.__setitem__('has_destination',False))):
            bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
                if c['value']==7 and c['version']==1 and c['mask']==1)
            getter=next(w for w in item['witnesses'] if w.get('channel')==0 and w['pc']==0)
            mutate(getter);item['scene']['observed']['witnesses']=deepcopy(item['witnesses'])
            reject(bad,'getter result')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==1)
        item['scene']['checkpoint']['epoch']=123
        reject(bad,'checkpoint is not bound')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==1)
        item['scene']['checkpoint']['control_generation']+=1
        reject(bad,'checkpoint is not bound')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==1)
        item['scene']['checkpoint']['view_id']=2
        reject(bad,'checkpoint differs')
        for field,pattern,value in (
            ('actors','actor snapshot is incomplete',None),
            ('scene_candidates','scene candidates are missing',None),
            ('catalog_sha256','bound schema/catalog digest',None),
            ('schema','bound schema/catalog digest','forged-scene')):
            bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
                if c['value']==7 and c['version']==1 and c['mask']==0)
            if value is None:item['scene'].pop(field)
            else:item['scene'][field]=value
            reject(bad,pattern)
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==0)
        item['scene']['scene_candidates']=[x for x in item['scene']['scene_candidates']
            if x['anchor']['pc']!=16]
        reject(bad,'both authored branch candidates')
        bad=deepcopy(receipts);item=next(c for c in bad[1]['cases']
            if c['value']==7 and c['version']==1 and c['mask']==0)
        item['scene']['catalog_sha256']='0'*64
        reject(bad,'catalog digest changes')
        bad=deepcopy(receipts);item=next(c for c in bad[0]['cases']
            if c['case']=='direct_ff' and c['version']==1 and c['mask']==1)
        forged={'sequence':len(item['witnesses'])+1,'channel':1,'selected_mask':1,
                'phase':0,'generation':1}
        item['witnesses'].append(forged)
        item['scene']['observed']['witnesses']=deepcopy(item['witnesses'])
        item['scene']['observed']['observation']['eligible'][1]+=1
        item['scene']['observed']['observation']['stored'][1]+=1
        reject(bad,'channel, ordering, or phase')
        bad=deepcopy(receipts);bad[0]['allow_partial_retirements']=True
        reject(bad,'partial retirement')

    def position_receipt(self,binary='a'*64):
        cases=[]
        for version,case_map in POSITION_CASES.items():
            for name,variables in case_map.items():
                for axis in ('x','y'):
                    for variable in variables:
                        plan=position_program(version,name,axis,bool(variable));code=plan['code'];digest=sha256(code).hexdigest()
                        for mask in (0,1,2,3):
                            witnesses=[]
                            if mask&1:
                                for ordinal,(pc,size,opcode,handler_id,handler) in enumerate(plan['spans'],1):
                                    frontier=pc+size;raw=code[pc:frontier]
                                    row={'sequence':len(witnesses)+1,'channel':0,'selected_mask':mask,
                                        'phase':0,'retired':ordinal,'generation':1,'slot':0,'slot_generation':0,
                                        'pc':pc,'next_pc':frontier,'opcode':opcode,'bytes':raw.hex(),
                                        'source':{'version':version,'dialect':'classic','kind':3,'id':1,
                                            'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                                            'body_size':len(code),'resource_kind':0,'resource_id':0},
                                        'decoded':{'size':size,'next':frontier,'branch':-1,'conditional':0,
                                            'handler_id':handler_id,'handler':handler},
                                        'branch_taken':False,
                                        'transfer':{'has_active':True,'active_kind':3,'active_id':1,
                                            'active_hash':digest,'active_slot':0,'active_generation':0,
                                            'active_pc':frontier}}
                                    if pc==plan['query_pc']:
                                        row.update(destination=40,destination_after=plan['result'],
                                            resolved_signed=[0,257 if name=='v0_wide_no_actor' else
                                                65537 if name=='wide_positive' else -1 if name=='negative_no_actor' else
                                                1 if name=='actor' else 0 if name in ('zero_no_actor','v0_actor0') else 7])
                                    witnesses.append(row)
                            if mask&2:
                                witnesses.append({'sequence':len(witnesses)+1,'channel':1,
                                    'selected_mask':mask,'phase':1})
                            cases.append({'case':name,'axis':axis,'opcode':plan['opcode'],'version':version,
                                'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':digest,
                                'outcome':plan['expectation'],'status':plan['status'],'fault':plan['fault'],
                                'retired':plan['retired'],'witnesses':witnesses,'passed':True})
        return {'schema':'fdisbull-object-position-native-1','binary_sha256':binary,'cases':cases}

    def test_object_position_import_requires_exact_328_contexts_and_root_retirements(self):
        audit,registry=self.fixtures()
        handlers={20:'o2_getActorX',21:'o2_getActorY',95:'o5_move',63:'o2_subtract',3:'o2_add',105:'o5_stopObjectCode'}
        for hid,name in handlers.items():registry['handlers'][hid-1]['handler']=name
        opcode_handlers={(0,0x47):(20,'o2_getActorX'),(0,0x27):(21,'o2_getActorY'),
            (0,0xc7):(20,'o2_getActorX'),(0,0xa7):(21,'o2_getActorY'),
            (1,0x43):(20,'o2_getActorX'),(1,0x23):(21,'o2_getActorY'),
            (1,0xc3):(20,'o2_getActorX'),(1,0xa3):(21,'o2_getActorY'),
            (2,0x43):(20,'o2_getActorX'),(2,0x23):(21,'o2_getActorY'),
            (2,0xc3):(20,'o2_getActorX'),(2,0xa3):(21,'o2_getActorY'),
            (0,0x1a):(95,'o5_move'),(1,0x1a):(95,'o5_move'),(2,0x1a):(95,'o5_move'),
            (0,0x5a):(3,'o2_add'),(1,0x5a):(3,'o2_add'),(2,0x5a):(3,'o2_add'),
            (0,0x3a):(63,'o2_subtract'),(1,0x3a):(63,'o2_subtract'),(2,0x3a):(63,'o2_subtract'),
            (0,0):(105,'o5_stopObjectCode'),(1,0):(105,'o5_stopObjectCode'),(2,0):(105,'o5_stopObjectCode')}
        for row in audit['rows']:
            key=(int(row['version']),int(row['opcode']))
            if key in opcode_handlers:
                row['handler_id'],row['source_handler']=opcode_handlers[key]
            else:
                row['source_handler']=handlers.get(int(row['handler_id']),row['source_handler'])
        receipt=self.position_receipt();binary='a'*64
        ledger=build_ledger(json.dumps(audit).encode(),json.dumps(registry).encode(),[receipt],
                            binary_sha256=binary,witness_only=True)
        self.assertEqual((ledger['summary']['witness_retirements'],
                          ledger['summary']['witness_state_tested_contexts'],
                          ledger['summary']['witness_diagnostic_contexts'],
                          ledger['summary']['witness_unsupported_contexts']),(296,216,112,0))
        for version,opcode in ((0,0x47),(0,0x27),(0,0xc7),(0,0xa7),
                               (1,0x43),(1,0x23),(1,0xc3),(1,0xa3),
                               (2,0x43),(2,0x23),(2,0xc3),(2,0xa3)):
            row=next(x for x in ledger['rows'] if x['version']==version and x['opcode']==opcode)
            self.assertTrue(row['dialects']['classic']['1']['observed_cases'],(version,opcode))

        def rejects(mutator,pattern='object-position'):
            bad=deepcopy(receipt);mutator(bad)
            with self.subTest(mutator=mutator.__name__),self.assertRaisesRegex(ValueError,pattern):
                build_ledger(json.dumps(audit).encode(),json.dumps(registry).encode(),[bad],
                             binary_sha256=binary,witness_only=True)
        rejects(lambda r:r['cases'].pop(),'context matrix')
        rejects(lambda r:r['cases'].append(deepcopy(r['cases'][0])),'duplicate object-position')
        rejects(lambda r:r['cases'][0].__setitem__('code_hex','ff'),'authored bytes')
        rejects(lambda r:r['cases'][0].__setitem__('status',5),'terminal')
        rejects(lambda r:r['cases'][0].__setitem__('opcode',0x27),'authored bytes')
        def wrong_handler(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='local' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['decoded']['handler']='o2_getActorY'
        rejects(wrong_handler,'retired instruction')
        def wrong_frontier(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='local' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['transfer']['active_pc']+=1
        rejects(wrong_frontier,'root instruction identity')
        def wrong_result(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='local' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['destination_after']+=1
        rejects(wrong_result,'exact query result')
        def noninteger_result(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='local' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['destination_after']=9.0
        rejects(noninteger_result,'exact query result')
        def taken_fallthrough(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='local' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['branch_taken']=True
        rejects(taken_fallthrough,'exact query result')
        def boolean_operand(r):
            case=next(c for c in r['cases'] if c['version']==1 and c['case']=='actor' and c['axis']=='x' and c['mask']==1 and c['opcode']&0x80)
            case['witnesses'][1]['resolved_signed'][1]=True
        rejects(boolean_operand,'signed operand')
        def wrong_slot(r):
            case=next(c for c in r['cases'] if c['version']==0 and c['case']=='v0_actor0' and c['axis']=='x' and c['mask']==1)
            case['witnesses'][0]['slot']=1
        rejects(wrong_slot,'root instruction identity')
    def test_no_receipt_does_not_claim_coverage(self):
        a,r=self.fixtures();ledger=self.build(a,r)
        self.assertEqual((len(ledger['rows']),ledger['summary']['handlers']),(768,145))
        self.assertEqual(ledger['summary']['passing_case_contexts'],0)
        row=next(x for x in ledger['rows'] if x['version']==0 and x['opcode']==0x1a)
        self.assertIn('v0_byte_word',row['dialects']['classic']['0']['planned_cases'])
        self.assertFalse(row['dialects']['classic']['0']['observed_cases'])
        self.assertFalse(row['dialects']['nes']['0']['planned_cases'])
    def test_matching_receipt_is_context_specific(self):
        a,r=self.fixtures();case=next(c for c in CASES if c.name=='v0_byte_word')
        receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1','cases':[{'case':case.name,
                'version':0,'dialect':'classic','mask':1,'code_sha256':sha256(case.code).hexdigest(),'passed':True,
                'restart_replay':True,'asserted':{'status':case.status,'fault':case.fault,'pc':case.pc,
                    'retired':case.retired,'vars':{str(i):v for i,v in case.expected_vars}}}]}
        ledger=self.build(a,r,[receipt]); row=next(x for x in ledger['rows'] if x['version']==0 and x['opcode']==0x1a)
        self.assertEqual(row['dialects']['classic']['1']['observed_cases'],[case.name])
        self.assertFalse(row['dialects']['classic']['0']['observed_cases'])
        receipt['cases'][0]['code_sha256']='0'*64
        with self.assertRaises(ValueError):self.build(a,r,[receipt])

    def test_witness_only_ledger_excludes_legacy_case_inference(self):
        a,r=self.fixtures();case=next(c for c in CASES if c.name=='v0_byte_word')
        receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1','binary_sha256':'a'*64,
            'cases':[{'case':case.name,'version':0,'dialect':'classic','mask':1,
                'code_sha256':sha256(case.code).hexdigest(),'passed':True,'restart_replay':True,
                'asserted':{'status':case.status,'fault':case.fault,'pc':case.pc,'retired':case.retired,
                    'vars':{str(i):v for i,v in case.expected_vars}}}]}
        broad=build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[receipt],binary_sha256='a'*64)
        witness=build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[receipt],
                             binary_sha256='a'*64,witness_only=True)
        row=lambda out:next(x for x in out['rows'] if x['version']==0 and x['opcode']==0x1a)
        self.assertIn(case.name,row(broad)['dialects']['classic']['1']['observed_cases'])
        self.assertEqual(witness['summary']['passing_case_contexts'],0)
        self.assertEqual(witness['summary']['witness_retirements'],0)
        self.assertEqual(row(witness)['dialects']['classic']['1']['observed_cases'],[])

    def test_witness_only_still_rejects_duplicate_legacy_semantic_tokens(self):
        a,r=self.fixtures();case=next(c for c in CASES if c.name=='v0_byte_word')
        item={'case':case.name,'version':0,'dialect':'classic','mask':1,
            'code_sha256':sha256(case.code).hexdigest(),'passed':True,'restart_replay':True,
            'asserted':{'status':case.status,'fault':case.fault,'pc':case.pc,
                'retired':case.retired,'vars':{str(i):v for i,v in case.expected_vars}}}
        receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1',
                 'binary_sha256':'a'*64,'cases':[item]}
        with self.assertRaisesRegex(ValueError,'duplicate case receipt'):
            build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),
                [receipt,deepcopy(receipt)],binary_sha256='a'*64,witness_only=True)
    def test_duplicate_rows_and_bad_handler_rejected(self):
        a,r=self.fixtures();a['rows'][1]=a['rows'][0]
        with self.assertRaises(ValueError):self.build(a,r)

    def test_exact_binary_rejects_unbound_or_mixed_receipts(self):
        a,r=self.fixtures(); audit=json.dumps(a).encode(); registry=json.dumps(r).encode()
        receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1','cases':[]}
        for wrong in (None, 'b'*64):
            receipt['binary_sha256']=wrong
            with self.assertRaisesRegex(ValueError,'required binary'):
                build_ledger(audit,registry,[receipt],binary_sha256='a'*64)
        receipt['binary_sha256']='a'*64
        ledger=build_ledger(audit,registry,[receipt],binary_sha256='a'*64)
        self.assertEqual(ledger['summary']['exact_binary_sha256'],'a'*64)
        self.assertEqual(ledger['summary']['binary_sha256s'],['a'*64])
        with self.assertRaisesRegex(ValueError,'required binary identity'):
            build_ledger(audit,registry,[],binary_sha256='invalid')

    def test_actual_retirement_receipts_are_strict_and_scoped(self):
        a,r=self.fixtures();audit=json.dumps(a).encode();registry=json.dumps(r).encode()
        code=b'\x1a';digest=sha256(code).hexdigest();op=0x1a;handler=op%145+1
        row={'sequence':1,'channel':0,'selected_mask':1,'phase':0,'retired':1,'pc':0,'opcode':op,'bytes':code.hex(),
             'source':{'version':0,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,'resource_sha256':digest,'body_offset':0,'body_size':1,'resource_kind':0,'resource_id':0},
             'decoded':{'size':1,'next':1,'handler_id':handler,'handler':f'h{handler}'}}
        item={'case':'real','version':0,'dialect':'classic','mask':1,'code_hex':code.hex(),'code_sha256':digest,'outcome':'executed','status':3,'passed':True,'retired':1,'witnesses':[row]}
        receipt={'schema':'fdisbull-v0-actor-native-1','binary_sha256':'a'*64,'cases':[item]}
        def run(x):return build_ledger(audit,registry,x,binary_sha256='a'*64)
        ledger=run([receipt]);entry=next(x for x in ledger['rows'] if x['version']==0 and x['opcode']==op)
        self.assertEqual(entry['dialects']['classic']['1']['observed_cases'],['fdisbull-v0-actor-native-1:real'])
        self.assertEqual(ledger['summary']['witness_retirements'],1)
        for change in ('binary','hash','bytes','profile','handler','duplicate','sequence','missing_retired','ordinal','bool_mask','bool_phase','bool_source','bool_size','failed_relabel','missing_status'):
            bad=deepcopy(receipt);case=bad['cases'][0];w=case['witnesses'][0]
            if change=='binary':bad['binary_sha256']='b'*64
            if change=='hash':case['code_sha256']='0'*64
            if change=='bytes':w['bytes']='00'
            if change=='profile':w['source']['version']=1
            if change=='handler':w['decoded']['handler_id']=1
            if change=='duplicate':bad['cases'].append(deepcopy(case))
            if change=='sequence':case['witnesses'].append(deepcopy(w))
            if change=='missing_retired':del case['retired']
            if change=='ordinal':
                w2=deepcopy(w);w2['sequence']=2;case['witnesses'].append(w2);case['retired']=2
            if change=='bool_mask':w['selected_mask']=True
            if change=='bool_phase':w['phase']=False
            if change=='bool_source':w['source']['version']=False
            if change=='bool_size':w['decoded']['size']=True
            if change=='failed_relabel':case['status']=5
            if change=='missing_status':del case['status']
            with self.subTest(change=change),self.assertRaises(ValueError):run([bad])
        with self.assertRaises(ValueError):run([receipt,receipt])
        bad=deepcopy(receipt);bad['cases'][0]['outcome']='fault'
        self.assertEqual(run([bad])['summary']['witness_retirements'],0)
        bad=deepcopy(receipt);bad['cases'][0]['mask']=0;bad['cases'][0]['witnesses']=[]
        result=run([bad]);self.assertEqual(result['summary']['witness_retirements'],0)
        self.assertEqual(result['summary']['witness_state_tested_contexts'],1)
        bad=deepcopy(receipt);bad['cases'][0]['witnesses'][0]['source']['id']=2
        result=run([bad]);self.assertEqual(result['summary']['witness_retirements'],0)
        self.assertEqual(result['summary']['witness_foreign_source_contexts'],1)
        self.assertEqual(result['summary']['witness_unsupported_contexts'],1)
        with self.assertRaises(ValueError):self.build(a,r,[receipt])

    def test_follow_paused_success_requires_real_yield(self):
        a,r=self.fixtures();code=b'\x80\x00';digest=sha256(code).hexdigest();hid=0x80%145+1
        source={'version':1,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,'resource_sha256':digest,'body_offset':0,'body_size':2,'resource_kind':0,'resource_id':0}
        row={'sequence':1,'channel':0,'selected_mask':1,'phase':0,'retired':1,'pc':0,'opcode':0x80,'bytes':'80','source':source,
             'decoded':{'size':1,'next':1,'handler_id':hid,'handler':f'h{hid}'}}
        frame={'sequence':2,'channel':1,'phase':5,'camera_frame':{'epoch':1,'id':1}}
        item={'case':'frame','version':1,'dialect':'classic','mask':1,'code_hex':code.hex(),'code_sha256':digest,'outcome':'executed','status':4,'retired':1,'passed':True,'witnesses':[row,frame]}
        receipt={'schema':'fdisbull-ui-follow-native-1','binary_sha256':'a'*64,'cases':[item]}
        def run(x):return build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[x],binary_sha256='a'*64)
        self.assertEqual(run(receipt)['summary']['witness_retirements'],1)
        bad=deepcopy(receipt);bad['cases'][0]['status']=3
        with self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['cases'][0]['witnesses'][0]['phase']=5
        with self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['cases'][0]['witnesses'][0]['pc']=1;bad['cases'][0]['witnesses'][0]['bytes']='00';bad['cases'][0]['witnesses'][0]['opcode']=0;bad['cases'][0]['witnesses'][0]['decoded']['next']=2
        with self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['cases'][0]['outcome']='dependency';bad['cases'][0]['status']=6
        self.assertEqual(run(bad)['summary']['witness_retirements'],0)

    def test_generic_retirement_frontier_follows_native_branch_and_jump(self):
        binary='a'*64
        def proof(raw,pc,lexical_next,branch,conditional,taken,frontier,handler_id=27,handler='o2_ifStateLocked'):
            code=b'\0'*pc+raw+b'\0'*8;digest=sha256(code).hexdigest()
            row={'sequence':1,'channel':0,'selected_mask':1,'phase':0,'retired':1,
                 'slot':0,'slot_generation':0,'pc':pc,'next_pc':frontier,'opcode':raw[0],
                 'bytes':raw.hex(),'branch_taken':taken,
                 'source':{'version':1,'dialect':'classic','kind':3,'id':1,
                    'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                    'body_size':len(code),'resource_kind':0,'resource_id':0},
                 'decoded':{'size':len(raw),'next':lexical_next,'branch':branch,
                    'conditional':conditional,'handler_id':handler_id,'handler':handler},
                 'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                    'active_slot':0,'active_generation':0,'active_pc':frontier}}
            return {'schema':'fdisbull-generic-native-witness-1','binary_sha256':binary,
                'cases':[{'case':f'frontier-{pc}-{branch}-{taken}','version':1,'dialect':'classic',
                    'mask':1,'code_hex':code.hex(),'code_sha256':digest,'outcome':'executed',
                    'status':3,'fault':0,'retired':1,'passed':True,'witnesses':[row]}]}
        taken=proof(bytes.fromhex('2f01000300'),3,8,11,1,True,11)
        untaken=proof(bytes.fromhex('2f01000300'),3,8,11,1,False,8)
        jump=proof(bytes.fromhex('180400'),10,13,17,0,True,17,95,'o5_jumpRelative')
        for item in (taken,untaken,jump):
            records,*_=witness_cases(item,binary,set())
            self.assertEqual(len(records),1)
        bad=deepcopy(taken);bad['cases'][0]['witnesses'][0]['transfer']['active_pc']=8
        with self.assertRaisesRegex(ValueError,'generic retirement'):
            witness_cases(bad,binary,set())
        bad=deepcopy(jump);bad['cases'][0]['witnesses'][0]['branch_taken']=False
        with self.assertRaisesRegex(ValueError,'unconditional jump'):
            witness_cases(bad,binary,set())

    def test_narrator_33_context_import_keeps_long_loss_diagnostic_only(self):
        binary='a'*64
        admissions=[{'case':name,'version':2,'dialect':'classic','outcome':'admission_rejected',
            'reason':reason,'passed':True,'code_hex':NARRATOR_STANDARD.hex(),
            'code_sha256':sha256(NARRATOR_STANDARD).hexdigest()}
            for name,reason in NARRATOR_ADMISSIONS.items()]
        def spans(code,version,name):
            if name=='long_loss':return [(0,4),(4,4)]
            if name=='main_screen':return [(0,4),(4,4)]
            if version==0:return [(0,3),(3,3),(6,5),(11,1)]
            if name=='empty':return [(0,4),(4,4),(8,3),(11,1)]
            if name=='long':return [(0,4),(4,4),(8,51),(59,1)]
            return [(0,4),(4,4),(8,5),(13,1)]
        cases=[]
        for version,name,mask in sorted(NARRATOR_CONTEXTS):
            code=NARRATOR_CODES[(version,name)];digest=sha256(code).hexdigest()
            outcome='dependency' if name=='main_screen' else 'executed'
            retired=2 if name=='main_screen' else 4
            witnesses=[]
            if mask&1:
                for ordinal,(pc,size) in enumerate(spans(code,version,name),1):
                    raw=code[pc:pc+size];next_pc=pc+size
                    handler='o5_move' if pc<8 else 'o5_print' if raw[0]==0x14 else 'o5_stopObjectCode'
                    hid={'o5_move':95,'o5_print':97,'o5_stopObjectCode':105}[handler]
                    witnesses.append({'sequence':len(witnesses)+1,'channel':0,'selected_mask':mask,
                        'phase':0,'retired':ordinal,'generation':4,'slot':0,'slot_generation':0,
                        'pc':pc,'next_pc':next_pc,'opcode':raw[0],'bytes':raw.hex(),
                        'source':{'version':version,'dialect':'classic','kind':3,'id':1,
                            'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                            'body_size':len(code),'resource_kind':0,'resource_id':0},
                        'decoded':{'size':size,'next':next_pc,'branch':-1,'conditional':0,
                            'handler_id':hid,'handler':handler},'branch_taken':False,
                        'transfer':{'has_active':True,'active_kind':3,'active_id':1,
                            'active_hash':digest,'active_slot':0,'active_generation':0,'active_pc':next_pc}})
            if mask&2:
                witnesses.append({'sequence':len(witnesses)+1,'channel':1,'selected_mask':mask,'phase':1})
            case={'case':name,'version':version,'dialect':'classic','mask':mask,
                'code_hex':code.hex(),'code_sha256':digest,'outcome':outcome,
                'status':6 if outcome=='dependency' else 3,'fault':0,'retired':retired,
                'passed':True,'witnesses':witnesses}
            if name!='main_screen':case['history_complete']=name!='long_loss'
            cases.append(case)
        receipt={'schema':'fdisbull-dialog-narrator-native-1','binary_sha256':binary,
            'admission_rejections':admissions,'cases':cases}
        records,state,diagnostic,unsupported,foreign,admission_count=witness_cases(receipt,binary,set())
        self.assertEqual(len(cases),33);self.assertEqual(admission_count,6)
        self.assertEqual(len(records),56);self.assertEqual((state,diagnostic,unsupported,foreign),(29,4,1,0))
        long_loss=next(c for c in cases if c['case']=='long_loss')
        self.assertFalse(long_loss['history_complete'])
        self.assertFalse(any(row[4].endswith(':long_loss') for row in records))
        bad=deepcopy(receipt);bad['cases'].pop()
        with self.assertRaisesRegex(ValueError,'context matrix'):
            witness_cases(bad,binary,set())
        bad=deepcopy(receipt);bad['cases'][-1]['code_sha256']='0'*64
        with self.assertRaises(ValueError):witness_cases(bad,binary,set())
        def mutate_plain(change):
            bad=deepcopy(receipt)
            item=next(x for x in bad['cases'] if x['case']=='plain' and x['version']==1 and x['mask']==1)
            row=next(x for x in item['witnesses'] if x.get('channel')==0)
            change(row)
            with self.assertRaisesRegex(ValueError,'narrator retirement'):
                witness_cases(bad,binary,set())
        mutate_plain(lambda row: row['transfer'].__setitem__('active_slot',1))
        mutate_plain(lambda row: row['transfer'].__setitem__('active_hash','0'*64))
        mutate_plain(lambda row: row['transfer'].__setitem__('active_pc',row['decoded']['next']+1))
        mutate_plain(lambda row: row.__setitem__('slot',1))

    def test_v0_yield_and_v1_object_profiles_are_separate(self):
        a,r=self.fixtures();code=b'\x10\x00';digest=sha256(code).hexdigest();hid=0x10%145+1
        source={'version':0,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,'resource_sha256':digest,'body_offset':0,'body_size':2,'resource_kind':0,'resource_id':0}
        row={'sequence':1,'channel':0,'selected_mask':1,'phase':0,'retired':1,'pc':0,'opcode':0x10,'bytes':'10','source':source,
             'decoded':{'size':1,'next':1,'handler_id':hid,'handler':f'h{hid}'}}
        item={'case':'frame','version':0,'dialect':'classic','mask':1,'code_hex':code.hex(),'code_sha256':digest,'outcome':'executed','status':4,'retired':1,'passed':True,'witnesses':[row]}
        receipt={'schema':'fdisbull-ui-follow-v0-native-1','binary_sha256':'a'*64,'cases':[item]}
        def run(x):return build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[x],binary_sha256='a'*64)
        self.assertEqual(run(receipt)['summary']['witness_retirements'],1)
        bad=deepcopy(receipt);bad['cases'][0]['version']=1
        with self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['cases'][0]['code_hex']='8000';bad['cases'][0]['code_sha256']=sha256(b'\x80\x00').hexdigest()
        w=bad['cases'][0]['witnesses'][0];w.update(opcode=0x80,bytes='80');w['source'].update(code_sha256=bad['cases'][0]['code_sha256'],resource_sha256=bad['cases'][0]['code_sha256'])
        with self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['schema']='fdisbull-object-v1-native-1';bad['cases'][0]['status']=3
        with self.assertRaises(ValueError):run(bad)

    def test_owner_inventory_receipt_requires_retired_exact_binary_witness(self):
        a,r=self.fixtures();code=bytes.fromhex('29010007');digest=sha256(code).hexdigest()
        for handler_id,name in ((40,'o2_pickupObject'),(51,'o2_setOwnerOf')):
            r['handlers'][handler_id-1]['handler']=name
            for row in a['rows']:
                if int(row['handler_id'])==handler_id:row['source_handler']=name
        for row in a['rows']:
            if int(row['version'])==1 and int(row['opcode'])==0x29:
                row['handler_id']=51;row['source_handler']='o2_setOwnerOf'
        witness={'sequence':1,'channel':0,'selected_mask':1,'phase':0,'retired':1,
            'generation':1,'slot':0,'slot_generation':0,'pc':0,'next_pc':4,'opcode':0x29,'bytes':code.hex(),
            'source':{'version':1,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,
                'resource_sha256':digest,'body_offset':0,'body_size':len(code),'resource_kind':0,'resource_id':0},
            'decoded':{'size':4,'next':4,'handler_id':51,'handler':'o2_setOwnerOf'},
            'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                'active_slot':0,'active_generation':0,'active_pc':4}}
        case={'case':'owner_alias_29','version':1,'dialect':'classic','mask':1,'opcode':0x29,
            'code_hex':code.hex(),'code_sha256':digest,'expected_terminal':[3,0,4,1],
            'outcome':'executed','semantic_result':'changed','status':3,'fault':0,'retired':1,
            'passed':True,'witnesses':[witness]}
        receipt={'schema':'fdisbull-object-inventory-native-1','binary_sha256':'a'*64,'cases':[case]}
        def run(value):return build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[value],binary_sha256='a'*64)
        ledger=run(receipt)
        row=next(x for x in ledger['rows'] if x['version']==1 and x['opcode']==0x29)
        self.assertEqual(row['dialects']['classic']['1']['observed_cases'],
            ['fdisbull-object-inventory-native-1:owner_alias_29'])
        self.assertEqual(ledger['summary']['witness_retirements'],1)
        for mutation in ('binary','terminal','terminal_pc','status','retired','opcode','bytes','source',
                         'slot','generation','handler','missing_target','failed'):
            bad=deepcopy(receipt);c=bad['cases'][0];w=c['witnesses'][0]
            if mutation=='binary':bad['binary_sha256']='b'*64
            if mutation=='terminal':c['expected_terminal'][1]=13
            if mutation=='terminal_pc':c['expected_terminal'][2]=5
            if mutation=='status':c['status']=5
            if mutation=='retired':c['retired']=2
            if mutation=='opcode':c['opcode']=0x69
            if mutation=='bytes':w['bytes']='29000000'
            if mutation=='source':w['source']['resource_sha256']='0'*64
            if mutation=='slot':w['slot_generation']=1
            if mutation=='generation':w['generation']=0
            if mutation=='handler':w['decoded']['handler']='o2_pickupObject'
            if mutation=='missing_target':c['witnesses']=[]
            if mutation=='failed':c['outcome']='fault';c['semantic_result']='fault'
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):run(bad)
        diagnostic=deepcopy(receipt);diagnostic['cases'][0].update(
            outcome='dependency',semantic_result='pending',status=6,fault=0,retired=0,
            expected_terminal=[6,0,0,0],witnesses=[])
        self.assertEqual(run(diagnostic)['summary']['witness_retirements'],0)

    def test_text_print_receipt_credits_only_exact_retired_source_dispatches(self):
        a,r=self.fixtures()
        handlers={97:'o5_print',98:'o5_printEgo',105:'o5_stopObjectCode',
                  131:'o_print',132:'o_printEgo'}
        for hid,name in handlers.items():r['handlers'][hid-1]['handler']=name
        dispatch={
            (0,0x14):(131,'o_print'),(0,0x2e):(131,'o_print'),(0,0xae):(131,'o_print'),
            (0,0x94):(97,'o5_print'),(0,0x0d):(132,'o_printEgo'),(0,0x75):(132,'o_printEgo'),
            (1,0x14):(97,'o5_print'),(1,0x94):(97,'o5_print'),(1,0xd8):(98,'o5_printEgo'),
            (2,0x14):(97,'o5_print'),(2,0x94):(97,'o5_print'),(2,0xd8):(98,'o5_printEgo')}
        for row in a['rows']:
            key=(int(row['version']),int(row['opcode']))
            if key in dispatch:
                row['handler_id'],row['source_handler']=dispatch[key]
            elif int(row['opcode'])==0:
                row['handler_id'],row['source_handler']=105,'o5_stopObjectCode'
            if int(row['handler_id']) in handlers:
                row['source_handler']=handlers[int(row['handler_id'])]
        audit=json.dumps(a).encode();registry=json.dumps(r).encode()
        def receipt_case(version,name,opcode,handler,mask=1,outcome='executed'):
            if version==0 and name in ('direct_2e','direct_ae'):
                data=bytes((opcode,1,ord('A'),0))
            elif version==0 and name=='variable':data=bytes((opcode,40,ord('A'),0))
            elif version==0 and name in ('ego','ego_75'):data=bytes((opcode,ord('A'),0))
            elif version==0:data=bytes((opcode,1,ord('A'),0))
            elif name=='ego':data=bytes((opcode,ord('A'),0))
            else:data=bytes((opcode,40 if name=='variable' else 1,ord('A'),0))
            code=data+b'\0';digest=sha256(code).hexdigest();extent=len(data)
            witnesses=[]
            if mask&1 and outcome=='executed':
                def row(seq,pc,raw,op,hid,hname,ordinal,next_pc):
                    return {'sequence':seq,'channel':0,'selected_mask':mask,'phase':0,'retired':ordinal,
                        'generation':1,'slot':0,'slot_generation':0,'pc':pc,'next_pc':next_pc,
                        'opcode':op,'bytes':raw.hex(),
                        'source':{'version':version,'dialect':'classic','kind':3,'id':1,
                            'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                            'body_size':len(code),'resource_kind':0,'resource_id':0},
                        'decoded':{'size':len(raw),'next':next_pc,'handler_id':hid,'handler':hname},
                        'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                            'active_slot':0,'active_generation':0,'active_pc':next_pc}}
                witnesses.append(row(1,0,data,opcode,handlers_id(handler),handler,1,extent))
                witnesses.append(row(2,extent,b'\0',0,105,'o5_stopObjectCode',2,extent+1))
            case={'case':name,'version':version,'dialect':'classic','mask':mask,
                'code_hex':code.hex(),'code_sha256':digest,'outcome':outcome,
                'status':3 if outcome=='executed' else 6 if outcome=='dependency' else 5,
                'fault':0 if outcome!='fault' else 6 if name=='bad_actor' else 2,
                'retired':2 if outcome=='executed' else 0,
                'witnesses':witnesses,'passed':True}
            return case
        def handlers_id(name):return next(hid for hid,hname in handlers.items() if hname==name)
        cases=[]
        dispatch={(0,'direct'):(0x14,'o_print'),(0,'direct_2e'):(0x2e,'o_print'),
            (0,'direct_ae'):(0xae,'o_print'),(0,'variable'):(0x94,'o5_print'),
            (0,'ego'):(0x0d,'o_printEgo'),(0,'ego_75'):(0x75,'o_printEgo'),
            (0,'ego_wide'):(0x0d,'o_printEgo'),(0,'control'):(0x14,'o_print'),
            (1,'direct'):(0x14,'o5_print'),(1,'variable'):(0x94,'o5_print'),
            (1,'ego'):(0xd8,'o5_printEgo'),(2,'direct'):(0x14,'o5_print'),
            (2,'variable'):(0x94,'o5_print'),(2,'ego'):(0xd8,'o5_printEgo')}
        for version,case_map in TEXT_PRINT_CASES.items():
            for name,outcome in case_map.items():
                opcode,handler=dispatch.get((version,name),(0x14,'o_print' if version==0 else 'o5_print'))
                for mask in (0,1,2,3):
                    cases.append(receipt_case(version,name,opcode,handler,mask=mask,outcome=outcome))
        admissions=[]
        for version in range(3):
            raw=bytes.fromhex('140141c2400000')
            admissions.append({'case':'invalid_profile','version':version,'dialect':'classic',
                'code_hex':raw.hex(),'code_sha256':sha256(raw).hexdigest(),
                'reason':'SCUMM_FULL: text conversion profile unavailable',
                'outcome':'admission_rejected','passed':True})
        receipt={'schema':'fdisbull-text-print-native-1','binary_sha256':'a'*64,
                 'cases':cases,'admission_rejections':admissions}
        def run(value):return build_ledger(audit,registry,[value],binary_sha256='a'*64)
        ledger=run(receipt)
        for version,name,opcode in ((0,'direct',0x14),(0,'direct_2e',0x2e),(0,'direct_ae',0xae),
                                    (0,'variable',0x94),(0,'ego',0x0d),(0,'ego_75',0x75),
                                    (1,'direct',0x14),(1,'variable',0x94),(1,'ego',0xd8),
                                    (2,'direct',0x14),(2,'variable',0x94),(2,'ego',0xd8)):
            row=next(x for x in ledger['rows'] if x['version']==version and x['opcode']==opcode)
            self.assertIn('fdisbull-text-print-native-1:'+name,row['dialects']['classic']['1']['observed_cases'],
                          (version,opcode,name))
        self.assertEqual(ledger['summary']['witness_admission_rejections'],3)
        self.assertEqual(ledger['summary']['witness_diagnostic_contexts'],80)
        self.assertEqual(ledger['summary']['witness_retirements'],56)
        for mutation in ('binary','alias_handler','witness_bytes','source','ordinal','terminal',
                         'drop_alias','bad_admission','duplicate_admission','uncredited_mask'):
            bad=deepcopy(receipt)
            c=next(x for x in bad['cases'] if x['case']=='direct' and x['version']==0 and x['mask']==1)
            w=c['witnesses'][0]
            if mutation=='binary':bad['binary_sha256']='b'*64
            if mutation=='alias_handler':
                c=next(x for x in bad['cases'] if x['case']=='ego_75' and x['mask']==1)
                c['witnesses'][0]['decoded']['handler']='o_print'
            if mutation=='witness_bytes':w['bytes']='00000000'
            if mutation=='source':w['source']['resource_sha256']='0'*64
            if mutation=='ordinal':w['retired']=2
            if mutation=='terminal':c['status']=5
            if mutation=='drop_alias':bad['cases']=[x for x in bad['cases'] if not(x['version']==0 and x['case']=='ego_75')]
            if mutation=='bad_admission':bad['admission_rejections'][0]['reason']='other'
            if mutation=='duplicate_admission':bad['admission_rejections'].append(deepcopy(bad['admission_rejections'][0]))
            if mutation=='uncredited_mask':
                bad['cases']=[x for x in bad['cases'] if not(x['version']==0 and x['case']=='ego_75')]
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):run(bad)

        # Schema 2 explicitly opts into the converted control values 4 and 7.
        # Keep schema 1 above as the historical receipt contract.
        modern=deepcopy(receipt);modern['schema']='fdisbull-text-print-native-2'
        modern['converted_controls']=[4,7]
        for case in modern['cases']:
            if case['case']!='control':continue
            version,mask=case['version'],case['mask'];code=TEXT_PRINT_CONTROL_CODE;digest=sha256(code).hexdigest()
            case.update(code_hex=code.hex(),code_sha256=digest,outcome='executed',status=3,fault=0,retired=2)
            case['witnesses']=[]
            if mask&1:
                handler_id,handler=(131,'o_print') if version==0 else (97,'o5_print')
                def print_row(sequence,pc,raw,opcode,hid,hname,ordinal,next_pc):
                    return {'sequence':sequence,'channel':0,'selected_mask':mask,'phase':0,'retired':ordinal,
                        'generation':1,'slot':0,'slot_generation':0,'pc':pc,'next_pc':next_pc,
                        'opcode':opcode,'bytes':raw.hex(),
                        'source':{'version':version,'dialect':'classic','kind':3,'id':1,
                            'code_sha256':digest,'resource_sha256':digest,'body_offset':0,
                            'body_size':len(code),'resource_kind':0,'resource_id':0},
                        'decoded':{'size':len(raw),'next':next_pc,'branch':-1,'conditional':0,
                            'handler_id':hid,'handler':hname},
                        'branch_taken':False,
                        'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                            'active_slot':0,'active_generation':0,'active_pc':next_pc}}
                case['witnesses']=[print_row(1,0,code[:6],0x14,handler_id,handler,1,6),
                    print_row(2,6,code[6:],0,105,'o5_stopObjectCode',2,7)]
        modern_ledger=run(modern)
        self.assertEqual((modern_ledger['summary']['witness_state_tested_contexts'],
                          modern_ledger['summary']['witness_diagnostic_contexts'],
                          modern_ledger['summary']['witness_retirements'],
                          modern_ledger['summary']['witness_admission_rejections']),(64,72,64,3))
        row=next(x for x in modern_ledger['rows'] if x['version']==1 and x['opcode']==0x14)
        self.assertIn('fdisbull-text-print-native-2:control',row['dialects']['classic']['1']['observed_cases'])
        for mutation in ('profile','control_bytes','control_terminal','control_handler','missing_context'):
            bad=deepcopy(modern)
            control=next(x for x in bad['cases'] if x['version']==1 and x['case']=='control' and x['mask']==1)
            if mutation=='profile':bad['converted_controls']=[4]
            if mutation=='control_bytes':control['code_hex']='14014104070100';control['code_sha256']=sha256(bytes.fromhex(control['code_hex'])).hexdigest()
            if mutation=='control_terminal':control['outcome']='dependency';control['status']=6;control['retired']=0;control['witnesses']=[]
            if mutation=='control_handler':control['witnesses'][0]['decoded']['handler']='o_print'
            if mutation=='missing_context':bad['cases']=[x for x in bad['cases'] if not(x['version']==1 and x['case']=='control')]
            with self.subTest(schema2_mutation=mutation),self.assertRaises(ValueError):run(bad)

    def test_legacy_receipts_can_add_strict_retirement_rows_without_changing_old_semantics(self):
        a,r=self.fixtures(); audit=json.dumps(a).encode();registry=json.dumps(r).encode()
        case=next(c for c in CASES if c.name=='v0_byte_word')
        code=case.code;digest=sha256(code).hexdigest();opcodes=(0x1a,0x5a,0x00);spans=((0,3),(3,3),(6,1))
        rows=[]
        for sequence,((pc,size),opcode) in enumerate(zip(spans,opcodes),1):
            handler_id=opcode%145+1
            rows.append({'sequence':sequence,'channel':0,'selected_mask':1,'phase':0,'retired':sequence,
                'generation':1,'slot':0,'slot_generation':0,
                'pc':pc,'next_pc':pc+size,'opcode':opcode,'bytes':code[pc:pc+size].hex(),
                'source':{'version':0,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,
                    'resource_sha256':digest,'body_offset':0,'body_size':len(code),'resource_kind':0,'resource_id':0},
                'decoded':{'size':size,'next':pc+size,'branch':-1,'conditional':0,
                    'handler_id':handler_id,'handler':f'h{handler_id}'},'branch_taken':False,
                'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                    'active_slot':0,'active_generation':0,'active_pc':pc+size}})
        semantic={'case':case.name,'version':0,'dialect':'classic','mask':1,
            'code_sha256':digest,'passed':True,'restart_replay':True,
            'asserted':{'status':case.status,'fault':case.fault,'pc':case.pc,'retired':case.retired,
                'vars':{str(i):v for i,v in case.expected_vars}},
            'witness_code_hex':code.hex(),'outcome':'executed','status':3,'fault':0,
            'retired':3,'witnesses':rows}
        receipt={'schema':'fdisbull-scumm-full-runtime-test-receipt-1','binary_sha256':'a'*64,'cases':[semantic]}
        def run(x):return build_ledger(audit,registry,[x],binary_sha256='a'*64)
        ledger=run(receipt)
        self.assertEqual(ledger['summary']['witness_retirements'],3)
        self.assertEqual(ledger['summary']['witness_state_tested_contexts'],1)
        self.assertEqual(ledger['rows'][next(i for i,x in enumerate(ledger['rows'])
            if x['version']==0 and x['opcode']==0x1a)]['dialects']['classic']['1']['observed_cases'],
            ['v0_byte_word','fdisbull-generic-native-witness-1:fdisbull-scumm-full-runtime-test-receipt-1:v0_byte_word'])
        # Incomplete observation is valid as a historical semantic test, but
        # cannot turn its partial instruction list into opcode coverage.
        partial=deepcopy(receipt);partial['cases'][0]['witnesses'].pop()
        result=run(partial)
        self.assertEqual(result['summary']['witness_retirements'],0)
        self.assertEqual(result['summary']['witness_unsupported_contexts'],1)
        self.assertNotIn('fdisbull-generic-native-witness-1:v0_byte_word',
            next(x for x in result['rows'] if x['version']==0 and x['opcode']==0x1a)
                ['dialects']['classic']['1']['observed_cases'])
        # Phase-one service requests and phase-five inputs are never retirement
        # evidence. The actual completion rows at phase two are accepted.
        request=deepcopy(rows[0]);request.update(sequence=4,channel=1,phase=1,retired=0)
        later=deepcopy(rows[1]);later.update(sequence=5,phase=2,retired=2)
        service=deepcopy(receipt);service['cases'][0]['witnesses']=[request,later]
        result=run(service)
        self.assertEqual(result['summary']['witness_retirements'],0)
        for mutation in ('code_bytes','transfer','ordinal','source_hash','phase','terminal_split'):
            bad=deepcopy(receipt);row=bad['cases'][0]['witnesses'][0]
            if mutation=='code_bytes':row['bytes']='000000'
            elif mutation=='transfer':row['transfer']['active_pc']=99
            elif mutation=='ordinal':row['retired']=2
            elif mutation=='source_hash':row['source']['code_sha256']='0'*64
            elif mutation=='phase':row['phase']=5
            else:bad['cases'][0]['retired']=2
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):run(bad)
        legacy=deepcopy(receipt);del legacy['cases'][0]['witness_code_hex']
        del legacy['cases'][0]['outcome'];del legacy['cases'][0]['status']
        del legacy['cases'][0]['fault'];del legacy['cases'][0]['retired'];del legacy['cases'][0]['witnesses']
        self.assertEqual(run(legacy)['summary']['witness_retirements'],0)

    def test_camera_admissions_never_credit_execution(self):
        a,r=self.fixtures();code=b'\x00';digest=sha256(code).hexdigest()
        admission={'case':'scroll_nonresident','version':1,'dialect':'classic','code_hex':code.hex(),'code_sha256':digest,
                   'reason':'SCUMM_FULL: geometry room resource unavailable','outcome':'admission_rejected','passed':True}
        receipt={'schema':'fdisbull-camera-native-1','binary_sha256':'a'*64,'cases':[],'admission_rejections':[admission]}
        def run(x):return build_ledger(json.dumps(a).encode(),json.dumps(r).encode(),[x],binary_sha256='a'*64)
        self.assertEqual(run(receipt)['summary']['witness_retirements'],0)
        for key,value in [('reason','other'),('version',True),('code_sha256','0'*64)]:
            bad=deepcopy(receipt);bad['admission_rejections'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):run(bad)
        bad=deepcopy(receipt);bad['admission_rejections'].append(deepcopy(admission))
        with self.assertRaises(ValueError):run(bad)

    def test_service_receipt_is_context_bound(self):
        a,r=self.fixtures();case=RANDOM_CASES[0]
        item={'case':case.name,'version':0,'dialect':'classic','mask':1,'capacity':128,
              'code_sha256':sha256(case.code).hexdigest(),'passed':True,'request_max':case.maximum,
              'reply':case.reply,'destination_value':case.expected_destination,'prior_retired':case.prior_retired,
              'protocol':'request-reply-completion-reset'}
        receipt={'schema':'fdisbull-scumm-full-service-test-receipt-1','cases':[item]}
        ledger=self.build(a,r,[receipt]);row=next(x for x in ledger['rows'] if x['version']==0 and x['opcode']==0x16)
        self.assertEqual(row['dialects']['classic']['1']['observed_cases'],['service:'+case.name])
        item['reply']=1
        with self.assertRaises(ValueError):self.build(a,r,[receipt])
        a,r=self.fixtures();a['rows'][0]['source_handler']='wrong'
        with self.assertRaises(ValueError):self.build(a,r)

    def test_witness_only_imports_optional_service_rows_and_separates_capacity(self):
        a,r=self.fixtures();audit=json.dumps(a).encode();registry=json.dumps(r).encode()
        case=RANDOM_CASES[0];code=case.code;digest=sha256(code).hexdigest();handler_ids={}
        for opcode in (0x16,0x00):
            handler_ids[opcode]=opcode%145+1
        def retirement(sequence,pc,raw,opcode,ordinal):
            hid=handler_ids[opcode];next_pc=pc+len(raw)
            return {'sequence':sequence,'channel':0,'selected_mask':3,'phase':2,'retired':ordinal,
                'generation':1,'slot':0,'slot_generation':0,'pc':pc,'next_pc':next_pc,
                'opcode':opcode,'bytes':raw.hex(),
                'source':{'version':0,'dialect':'classic','kind':3,'id':1,'code_sha256':digest,
                    'resource_sha256':digest,'body_offset':0,'body_size':len(code),'resource_kind':0,'resource_id':0},
                'decoded':{'size':len(raw),'next':next_pc,'branch':-1,'conditional':0,
                    'handler_id':hid,'handler':f'h{hid}'},'branch_taken':False,
                'transfer':{'has_active':True,'active_kind':3,'active_id':1,'active_hash':digest,
                    'active_slot':0,'active_generation':0,'active_pc':next_pc}}
        full=[retirement(1,0,code[:3],0x16,1),retirement(2,3,code[3:4],0x00,2),
              {'sequence':3,'channel':1,'selected_mask':3,'phase':1,'request_id':1}]
        cases=[]
        for capacity,witnesses in ((128,full),(1,full[:1])):
            cases.append({'case':case.name,'version':0,'dialect':'classic','mask':3,'capacity':capacity,
                'code_sha256':digest,'passed':True,'request_max':case.maximum,'reply':case.reply,
                'destination_value':case.expected_destination,'prior_retired':case.prior_retired,
                'protocol':'request-reply-completion-reset','witness_code_hex':code.hex(),
                'outcome':'executed','status':3,'fault':0,'retired':2,'witnesses':deepcopy(witnesses)})
        receipt={'schema':'fdisbull-scumm-full-service-test-receipt-1','binary_sha256':'a'*64,'cases':cases}
        ledger=build_ledger(audit,registry,[receipt],binary_sha256='a'*64,witness_only=True)
        self.assertEqual(ledger['summary']['passing_service_contexts'],0)
        self.assertEqual(ledger['summary']['witness_retirements'],2)
        self.assertEqual(ledger['summary']['witness_unsupported_contexts'],1)
        row=next(x for x in ledger['rows'] if x['version']==0 and x['opcode']==0x16)
        self.assertTrue(any(':capacity=128' in label for label in row['dialects']['classic']['3']['observed_cases']))
        self.assertFalse(any(label.endswith(':capacity=1') for label in row['dialects']['classic']['3']['observed_cases']))

if __name__=='__main__':unittest.main()
