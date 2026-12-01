#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from actor_snapshot_v2_composition import actor_bytes_v2,compose_full_actors_v2
from full_actor_composition import actor_bytes,compose_full_actors,SceneInputError
from test_full_actor_composition import ActorSnapshotTests

class SnapshotV2Tests(unittest.TestCase):
    def test_wide_values_and_v1_compatibility(self):
        code,catalog,state,actors=ActorSnapshotTests().fixture()
        self.assertEqual(compose_full_actors(code=code,catalog_bytes=catalog,state=state,actors=actors)['schema'],
                         'fdisbull-scumm-full-actor-snapshot-1')
        data=json.loads(catalog);data['actor_context']['snapshot_version']=2
        catalog=json.dumps(data).encode();digest=sha256(catalog).hexdigest()
        state['catalog_sha256']=actors['catalog_sha256']=digest;actors['schema']='fdisbull-scumm-full-actors-2'
        for value in (0,255,256,65535):
            actors['actors'][1]['costume']=value
            raw=actor_bytes_v2(actors);self.assertEqual(len(raw),94)
            self.assertEqual(raw[12+41+17:12+41+19],value.to_bytes(2,'little'))
            state['actor_state_sha256']=actors['actor_state_sha256']=sha256(raw).hexdigest()
            packet=compose_full_actors_v2(code=code,catalog_bytes=catalog,state=state,actors=actors)
            self.assertEqual(packet['actors'][1]['costume'],value)
        bad=deepcopy(actors);bad['actors'][1]['costume']=256
        with self.assertRaises(SceneInputError):compose_full_actors_v2(code=code,catalog_bytes=catalog,state=state,actors=bad)
        data['actor_context']['snapshot_version']=True;bad_catalog=json.dumps(data).encode()
        with self.assertRaises(SceneInputError):compose_full_actors_v2(code=code,catalog_bytes=bad_catalog,state=state,actors=actors)
        self.assertEqual(actor_bytes(ActorSnapshotTests().fixture()[3])[0],1)
if __name__=='__main__':unittest.main()
