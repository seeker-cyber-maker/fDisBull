#!/usr/bin/env python3
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from resource_context_composition import bind_resource_context,SceneInputError,VIEW_MAX

class ResourceContextTests(unittest.TestCase):
    def test_current_snapshot_identity_and_digest(self):
        empty={'count':0,'bounds_known':True,'entries_complete':True,'rows':[]}
        row={'id':0,'backing':'available','size':4,'sha256':'b'*64,'path':'costume.bin',
             'initial_resident':False,'initial_locked':False}
        ctx={'schema':'fdisbull-scumm-full-resources-1','game':'other','script_aliases':[],
             'tables':{'costume':{'count':1,'bounds_known':True,'entries_complete':True,'rows':[row]},
                       'room':empty,'script':empty,'sound':empty}}
        catalog=json.dumps({'resource_context':ctx}).encode();digest=sha256(catalog).hexdigest()
        nested={'schema':'fdisbull-scumm-full-resource-state-1','version':2,'dialect':0,'reset_epoch':1,
                'manifest_sha256':digest,'catalog_sha256':digest,
                'index_tables':[{'kind':1,'count':0,'bounds_known':1,'entries_complete':1},
                    {'kind':2,'count':0,'bounds_known':1,'entries_complete':1},
                    {'kind':3,'count':1,'bounds_known':1,'entries_complete':1},
                    {'kind':4,'count':0,'bounds_known':1,'entries_complete':1}],
                'resources':[{'kind':3,'scumm_type':0,'id':0,'size':4,'backing':0,'sha256':'b'*64,
                              'view_id':VIEW_MAX+1,'view_generation':1,'resident':1,'locked':0}]}
        canonical=json.dumps(nested,separators=(',',':'));snap=sha256(canonical.encode()).hexdigest()
        state={'version':2,'dialect':'classic','catalog_sha256':digest,'epoch':1,'control_generation':2,
               'retired':3,'pc':4,'view_id':1,'resource_context_sha256':snap}
        wrapper={'schema':'fdisbull-scumm-full-resource-context-1','state':nested,'canonical_state_json':canonical,**state}
        bank={'full':True,'catalog_sha256':digest};bound,packet=bind_resource_context(catalog_bytes=catalog,state=state,wrapper=wrapper,bank=bank)
        self.assertEqual(bound['resource_context'][(0,0)]['resident'],1);self.assertEqual(len(packet['resources']),1)
        for kind in ('checkpoint','digest','state','source'):
            bad=deepcopy(wrapper)
            if kind=='checkpoint':bad['epoch']=2
            elif kind=='digest':bad['resource_context_sha256']='0'*64
            elif kind=='state':bad['state']['resources'][0]['resident']=0
            else:bad['state']['resources'][0]['view_id']=2
            with self.subTest(kind=kind),self.assertRaises(SceneInputError):
                bind_resource_context(catalog_bytes=catalog,state=state,wrapper=bad,bank=bank)
    def test_alias_body_and_cross_snapshot_residency(self):
        code=b'AB';empty={'count':0,'bounds_known':True,'entries_complete':True,'rows':[]}
        row={'id':2,'backing':'available','size':4,'sha256':'b'*64,'path':'script.bin',
             'body_offset':2,'body_size':2,'body_sha256':sha256(code).hexdigest(),
             'initial_resident':False,'initial_locked':False}
        ctx={'schema':'fdisbull-scumm-full-resources-1','game':'other','script_aliases':[{'script_id':2,'resource_id':2}],
             'tables':{'costume':empty,'room':empty,'sound':empty,
                       'script':{'count':3,'bounds_known':True,'entries_complete':False,'rows':[row]}}}
        catalog=json.dumps({'resource_context':ctx}).encode();digest=sha256(catalog).hexdigest()
        nested={'schema':'fdisbull-scumm-full-resource-state-1','version':2,'dialect':0,'reset_epoch':1,
          'manifest_sha256':digest,'catalog_sha256':digest,
          'index_tables':[{'kind':1,'count':0,'bounds_known':1,'entries_complete':1},
                          {'kind':2,'count':3,'bounds_known':1,'entries_complete':0},
                          {'kind':3,'count':0,'bounds_known':1,'entries_complete':1},
                          {'kind':4,'count':0,'bounds_known':1,'entries_complete':1}],
          'resources':[{'kind':2,'scumm_type':2,'id':2,'size':4,'backing':0,'sha256':'b'*64,
                        'view_id':VIEW_MAX+1,'view_generation':1,'resident':1,'locked':0}]}
        state={'version':2,'dialect':'classic','catalog_sha256':digest,'epoch':1,'control_generation':2,
               'retired':3,'pc':4,'view_id':1}
        bank={'full':True,'scheduler':True,'catalog_sha256':digest,'script_views':{1:1,2:2},
              'sources':{('view',1):{'code':b'X'},('view',2):{'code':code}},
              'resource_snapshot':[{'id':2,'resident':True}]}
        def wrap(value):
            canonical=json.dumps(value,separators=(',',':'));h=sha256(canonical.encode()).hexdigest()
            current={**state,'resource_context_sha256':h}
            return current,{'schema':'fdisbull-scumm-full-resource-context-1','state':value,
                            'canonical_state_json':canonical,**current}
        current,wrapper=wrap(nested);bind_resource_context(catalog_bytes=catalog,state=current,wrapper=wrapper,bank=bank)
        changed=deepcopy(nested);changed['resources'][0]['resident']=0
        current,wrapper=wrap(changed)
        with self.assertRaises(SceneInputError):bind_resource_context(catalog_bytes=catalog,state=current,wrapper=wrapper,bank=bank)
        changed=deepcopy(nested);changed['version']=True;current,wrapper=wrap(changed)
        with self.assertRaises(SceneInputError):bind_resource_context(catalog_bytes=catalog,state=current,wrapper=wrapper,bank=bank)
        bad_bank=deepcopy(bank);bad_bank['sources'][('view',2)]['code']=b'AX';current,wrapper=wrap(nested)
        with self.assertRaises(SceneInputError):bind_resource_context(catalog_bytes=catalog,state=current,wrapper=wrapper,bank=bad_bank)
        bad_ctx=deepcopy(ctx);bad_ctx['tables']['script']['bounds_known']=False
        bad_catalog=json.dumps({'resource_context':bad_ctx}).encode();bad_hash=sha256(bad_catalog).hexdigest()
        bad_nested=deepcopy(nested);bad_nested['manifest_sha256']=bad_nested['catalog_sha256']=bad_hash
        bad_nested['index_tables'][1]['bounds_known']=0;bad_state=deepcopy(state);bad_state['catalog_sha256']=bad_hash
        canonical=json.dumps(bad_nested,separators=(',',':'));bad_state['resource_context_sha256']=sha256(canonical.encode()).hexdigest()
        bad_wrapper={'schema':'fdisbull-scumm-full-resource-context-1','state':bad_nested,'canonical_state_json':canonical,**bad_state}
        bad_bank=deepcopy(bank);bad_bank['catalog_sha256']=bad_hash
        with self.assertRaises(SceneInputError):
            bind_resource_context(catalog_bytes=bad_catalog,state=bad_state,wrapper=bad_wrapper,bank=bad_bank)
if __name__=='__main__':unittest.main()
