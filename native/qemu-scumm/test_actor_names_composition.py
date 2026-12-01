#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from actor_names_composition import compose_actor_names,SceneInputError

class NameSnapshotTests(unittest.TestCase):
    def test_source_span_and_digest(self):
        code=bytes.fromhex('13010303ff04002a7800');h=lambda b:sha256(b).hexdigest()
        catalog=json.dumps({'actor_context':{'actor_count':2,'names_enabled':True,'name_translation':False}}).encode()
        state={'catalog_sha256':h(catalog),'epoch':1,'control_generation':2,'retired':1,'pc':10,'view_id':3}
        source={'view_id':3,'resource_kind':2,'resource_id':8,'resource_sha256':h(code),
                'body_offset':0,'body_size':len(code),'code_sha256':h(code)}
        rows=[{'id':0,'present':False,'source':None,'instruction_pc':0,'start':0,'size':0},
              {'id':1,'present':True,'source':source,'instruction_pc':0,'start':4,'size':6}]
        raw=(2).to_bytes(4,'little')+bytes(161)+b'\x01'+b''.join(x.to_bytes(4,'little') for x in
             (3,2,8,0,len(code),0,4,6))+h(code).encode()*2
        state['actor_names_sha256']=h(raw)
        names={'schema':'fdisbull-scumm-full-actor-names-1','names':rows,**state}
        bank={'catalog_sha256':h(catalog),'sources':{('view',3):{'code':code,'resource_kind':2,
              'resource_id':8,'resource_sha256':h(code),'body_offset':0}}}
        self.assertEqual(compose_actor_names(catalog_bytes=catalog,state=state,names=names,bank=bank)['names'][1]['size'],6)
        for kind in ('digest','view','empty','span'):
            bad=deepcopy(names)
            if kind=='digest':bad['actor_names_sha256']='0'*64
            elif kind=='view':bad['names'][1]['source']['view_id']=4
            elif kind=='empty':bad['names'][0]['size']=1
            else:bad['names'][1]['size']=4
            with self.subTest(kind=kind),self.assertRaises(SceneInputError):
                compose_actor_names(catalog_bytes=catalog,state=state,names=bad,bank=bank)
if __name__=='__main__':unittest.main()
