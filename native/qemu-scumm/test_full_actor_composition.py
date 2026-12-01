#!/usr/bin/env python3
"""Authored actor snapshot digest and checkpoint tests."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from full_actor_composition import actor_bytes,compose_full_actors,SceneInputError

def row(i):
    return {'id':i,'sound':0,'talk_color':0,'speaking':0,'anim_repeat':0,'x':0,'y':0,
            'facing':0,'target_facing':0,'room':0,'moving':0,'costume':0,'visible':False,
            'ignore_turns':False,'need_redraw':False,'generation':0,'walkbox':0,'walk_dest_box':0,
            'walk_current_box':0,'walk_dest_x':0,'walk_dest_y':0,'walk_dest_dir':0,'walk_point3_x':0}

class ActorSnapshotTests(unittest.TestCase):
    def fixture(self):
        code=b'\x00';h=lambda b:sha256(b).hexdigest()
        context={'game':'maniac','maniac_v2_demo':False,'actor_count':2}
        catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
          'code_sha256':h(code),'code_size':1,'variable_count':3,'actor_context':context}).encode()
        state={'schema':'fdisbull-scumm-full-state-1','version':2,'dialect':'classic',
          'catalog_sha256':h(catalog),'sha256':h(code),'size':1,'variable_count':3,'view_id':1,
          'epoch':1,'control_generation':2,'retired':1,'pc':1,'status':3}
        actors={'schema':'fdisbull-scumm-full-actors-1','version':2,'dialect':'classic',
          'catalog_sha256':h(catalog),'room_known':True,'current_room':2,'ego_known':True,'ego_actor':1,
          'default_talk_color':9,'ego_positioned':False,'actors':[row(0),row(1)],
          **{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id')}}
        actors['actors'][1].update(x=10,y=20,room=1,talk_color=7)
        state['actor_state_sha256']=actors['actor_state_sha256']=h(actor_bytes(actors))
        return code,catalog,state,actors
    def test_current_snapshot_and_canonical_bytes(self):
        code,catalog,state,actors=self.fixture();raw=actor_bytes(actors)
        self.assertEqual(len(raw),92);self.assertEqual(raw[:12],bytes.fromhex('010200020001020101000900'))
        self.assertEqual(compose_full_actors(code=code,catalog_bytes=catalog,state=state,actors=actors)['actors'][1]['x'],10)
    def test_tamper_and_cross_checkpoint_rejected(self):
        code,catalog,state,actors=self.fixture()
        for field in ('value','epoch','bool_id'):
            mutated=deepcopy(actors)
            if field=='value':mutated['actors'][1]['x']+=1
            if field=='epoch':mutated['epoch']+=1
            if field=='bool_id':mutated['actors'][1]['id']=True
            with self.subTest(field=field),self.assertRaises(SceneInputError):
                compose_full_actors(code=code,catalog_bytes=catalog,state=state,actors=mutated)

    def test_variable_ego_binding_and_full_width(self):
        code,catalog,state,actors=self.fixture();data=json.loads(catalog);data['actor_context']['ego_var']=0
        catalog=json.dumps(data).encode();state['catalog_sha256']=actors['catalog_sha256']=sha256(catalog).hexdigest()
        for value in (1,-1,65537):
            state['vars']=[value,0,0];actors['ego_var']=0;actors['ego_var_value']=value
            actors['ego_actor']=value if 0<=value<2 else 65535
            state['actor_state_sha256']=actors['actor_state_sha256']=sha256(actor_bytes(actors)).hexdigest()
            result=compose_full_actors(code=code,catalog_bytes=catalog,state=state,actors=actors)
            self.assertEqual(result['qualification']['ego_binding']['value'],value)
            for field in ('index','value','effective'):
                bad=deepcopy(actors)
                if field=='index':bad['ego_var']=1
                elif field=='value':bad['ego_var_value']=2
                else:bad['ego_actor']=0
                with self.subTest(value=value,field=field),self.assertRaises(SceneInputError):
                    compose_full_actors(code=code,catalog_bytes=catalog,state=state,actors=bad)

if __name__=='__main__':unittest.main()
