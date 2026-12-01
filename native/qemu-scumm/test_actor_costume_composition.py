#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from actor_costume_composition import actor_costume_bytes,compose_actor_costume,SceneInputError

def row(index):
    return {'id':index,'needs_init':False,'anim_type':[0]*16,'anim_counter':0,'sound_counter':0,'sound_pos':0,
            'stopped':0,'current':[65535]*16,'start':[65535]*16,'end':[65535]*16,'frame':[65535]*16,
            'anim_progress':0,'frame_byte':0}
class CostumeSnapshotTests(unittest.TestCase):
    def test_snapshot_digest_and_malformed(self):
        rows=[row(0),row(1)];rows[1].update(anim_counter=7,anim_progress=4,frame_byte=255)
        context={'old_bundle_no_new_costumes':True,'snapshot_version':2,'actor_count':2,
                 'costume_state':deepcopy(rows),'palette':[0]*512}
        catalog=json.dumps({'actor_context':context}).encode();digest=sha256(catalog).hexdigest()
        state={'catalog_sha256':digest,'epoch':1,'control_generation':2,'retired':3,'pc':4,'view_id':1}
        costumes={'schema':'fdisbull-scumm-full-actor-costume-state-1','snapshot_version':2,'actors':rows,**state}
        raw=actor_costume_bytes(costumes);self.assertEqual(len(raw),310)
        self.assertEqual(raw[157+151:157+153],bytes((4,255)))
        state['actor_costume_state_sha256']=costumes['actor_costume_state_sha256']=sha256(raw).hexdigest()
        bank={'catalog_sha256':digest,'resource_context':{}}
        self.assertEqual(compose_actor_costume(catalog_bytes=catalog,state=state,costumes=costumes,bank=bank)['actors'][1]['frame_byte'],255)
        for mutation in ('digest','value','bool','checkpoint'):
            bad=deepcopy(costumes)
            if mutation=='digest':bad['actor_costume_state_sha256']='0'*64
            elif mutation=='value':bad['actors'][1]['frame'][0]=3
            elif mutation=='bool':bad['actors'][1]['anim_progress']=True
            else:bad['epoch']=2
            with self.subTest(mutation=mutation),self.assertRaises(SceneInputError):
                compose_actor_costume(catalog_bytes=catalog,state=state,costumes=bad,bank=bank)
if __name__=='__main__':unittest.main()
