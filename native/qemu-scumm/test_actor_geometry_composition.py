#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from actor_geometry_composition import compose_actor_geometry,SceneInputError

class GeometrySnapshotTests(unittest.TestCase):
    def test_binding_digest_and_stale_room(self):
        geometry_context={'room_id':4,'resource_id':4,'room_generation':7}
        catalog=json.dumps({'actor_context':{'geometry':geometry_context}}).encode();digest=sha256(catalog).hexdigest()
        raw_hash='c'*64;raw=(bytes((1,4))+(4).to_bytes(2,'little')+(1<<29).to_bytes(4,'little')+
           (7).to_bytes(8,'little')+(3).to_bytes(8,'little')+raw_hash.encode()+(1).to_bytes(2,'little')+bytes((160,)))
        h=sha256(raw).hexdigest();state={'catalog_sha256':digest,'epoch':1,'control_generation':2,'retired':3,
            'pc':4,'view_id':1,'actor_geometry_sha256':h}
        geom={'schema':'fdisbull-scumm-full-actor-geometry-1','room_id':4,'resource_id':4,
              'resource_view_id':1<<29,'room_generation':7,'resource_generation':3,'resource_sha256':raw_hash,
              'box_count':1,'flags':[160],**state}
        bank={'catalog_sha256':digest,'sources':{('view',1):{'code':b'X'}},'resource_context':{(1,4):{'backing':0,'resident':1,'view_id':1<<29,
                                                                  'view_generation':3,'sha256':raw_hash}}}
        actor={'source':{'catalog_sha256':digest,'view_id':1,'active_code_sha256':sha256(b'X').hexdigest()},
               'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc')},
               'context':{'room_known':True,'current_room':4}}
        self.assertEqual(compose_actor_geometry(catalog_bytes=catalog,state=state,geometry=geom,bank=bank,actor_snapshot=actor)['flags'],[160])
        for kind in ('generation','flags','room','resource','bool_flag','bool_room','actor_checkpoint','actor_view'):
            bad=deepcopy(geom);actor_bad=deepcopy(actor)
            if kind=='generation':bad['room_generation']=8
            elif kind=='flags':bad['flags'][0]=0
            elif kind=='room':actor_bad['context']['current_room']=5
            elif kind=='resource':bad['resource_generation']=4
            elif kind=='bool_flag':bad['flags'][0]=True
            elif kind=='bool_room':bad['room_id']=True
            elif kind=='actor_checkpoint':actor_bad['checkpoint']['epoch']=2
            else:actor_bad['source']['view_id']=2
            with self.subTest(kind=kind),self.assertRaises(SceneInputError):
                compose_actor_geometry(catalog_bytes=catalog,state=state,geometry=bad,bank=bank,actor_snapshot=actor_bad)
if __name__=='__main__':unittest.main()
