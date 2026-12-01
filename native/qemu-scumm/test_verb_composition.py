from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verb_composition import compose_verbs,vbt_bytes,vcp_bytes,SceneInputError,U16,U8,COORD

def fixture():
    root=b'A\0';child=b'B\0';h=lambda b:sha256(b).hexdigest();rows=[];comp=[]
    for i in range(100):
        v={'slot':i,**{k:0 for k in U16+U8},'name_pc':0,'name_size':0,'source':None};c={'slot':i,**{k:0 for k in COORD},'background_color':0};c['old_left']=-1;rows.append(v);comp.append(c)
    rows[1].update(id=7,mode=1,name_size=1,source={'view_id':2,'slot_generation':3,'code_sha256':h(child)})
    ctx={'profile':'classic_view_backed_1','game':'maniac','game_version':2,'demo':False,'charset':1,'highlight_color':14,'italian_language':False,'italian_text_fix_enabled':False,'name_translation_known':True,'name_translation_enabled':False,'verb_mouse_over':0,'rows':rows,'complement':comp}
    catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic','code_size':len(root),'code_sha256':h(root),'variable_count':128,'verb_context':ctx}).encode();ch=h(catalog)
    bank={'full':True,'version':2,'dialect':'classic','variable_count':128,'catalog_sha256':ch,'sources':{('view',1):{'code':root,'resource_kind':0,'resource_id':0,'resource_sha256':h(root),'body_offset':0},('view',2):{'code':child,'resource_kind':2,'resource_id':2,'resource_sha256':h(child),'body_offset':0}}}
    state={'schema':'fdisbull-scumm-full-state-1','version':2,'dialect':'classic','sha256':h(root),'code_sha256':h(root),'size':len(root),'variable_count':128,'status':3,'catalog_sha256':ch,'epoch':1,'control_generation':2,'retired':3,'pc':1,'view_id':1,'verb_table_epoch':2,'verb_table_generation':3,'verb_complement_epoch':4,'verb_complement_generation':5,'verb_ui_revision':6,'verb_user_state':0}
    cur=deepcopy(rows);cur[1]['source'].update(resource_kind=2,resource_id=2,resource_sha256=h(child),body_offset=0,body_size=2)
    verbs={'schema':'fdisbull-scumm-full-verbs-1','version':2,'dialect':'classic','catalog_sha256':ch,**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id','verb_table_epoch','verb_table_generation','verb_complement_epoch','verb_complement_generation','verb_ui_revision','verb_user_state')},'verb_mouse_over':0,'rows':cur,'complement':deepcopy(comp)}
    state['verb_table_sha256']=verbs['verb_table_sha256']=h(vbt_bytes(cur,2,2,3,ch,6,0));state['verb_complement_sha256']=verbs['verb_complement_sha256']=h(vcp_bytes(comp,2,4,5,ch,0));return catalog,state,verbs,bank

def test_verb_snapshot_and_forgery():
    catalog,state,verbs,bank=fixture()
    def compose(s=state,v=verbs,b=bank,c=catalog):return compose_verbs(catalog_bytes=c,state=s,verbs=v,bank=b)
    assert compose()['rows'][1]['source']['view_id']==2
    for kind in ('bool','range','source','span','generation','control','rowcount','digest','complement','mixed_checkpoint','bad_schema','negative_epoch','invalid_view','injected_active','child_active','scheduler','forged_root','bad_pc','state_version_bool','bank_version_bool','packet_version_bool','variable_count_bool','bad_resource_metadata'):
        s=deepcopy(state);v=deepcopy(verbs);b=deepcopy(bank)
        if kind=='bool':v['rows'][1]['id']=True
        elif kind=='range':v['complement'][1]['old_left']=32768
        elif kind=='source':v['rows'][1]['source'].update(view_id=1,code_sha256=sha256(b'A\0').hexdigest(),resource_kind=0,resource_id=0,resource_sha256=sha256(b'A\0').hexdigest())
        elif kind=='span':v['rows'][1]['name_size']=0
        elif kind=='generation':v['verb_table_generation']+=1
        elif kind=='control':v['verb_user_state']=True
        elif kind=='rowcount':v['rows'].pop()
        elif kind=='digest':v['verb_table_sha256']='0'*64
        elif kind=='complement':v['complement'][1]['old_left']=0
        elif kind=='mixed_checkpoint':v['retired']+=1
        elif kind=='bad_schema':s['schema']='arbitrary'
        elif kind=='negative_epoch':s['epoch']=v['epoch']=-1
        elif kind=='invalid_view':s['view_id']=v['view_id']=999999999999
        elif kind=='injected_active':
            s['view_id']=v['view_id']=3;b['sources'][('view',3)]={'code':b'Z'}
        elif kind=='child_active':s['view_id']=v['view_id']=2
        elif kind=='scheduler':b['scheduler']=True
        elif kind=='forged_root':b['sources'][('view',1)]['resource_id']=True
        elif kind=='bad_pc':s['pc']=v['pc']=3
        elif kind=='state_version_bool':s['version']=True
        elif kind=='bank_version_bool':b['version']=True
        elif kind=='packet_version_bool':v['version']=True
        elif kind=='variable_count_bool':s['variable_count']=True
        else:v['rows'][1]['source']['resource_id']=True
        with pytest.raises(SceneInputError):compose(s,v,b)

def test_scheduler_root_active_child_name_binding():
    from events3_composition import load_full_scheduler_views
    catalog,state,verbs,bank=fixture();cat=json.loads(catalog);root=b'A\0';child=b'B\0';h=lambda x:sha256(x).hexdigest()
    cat.update(scheduler='v2-global-pass',root_script_id=1,resources=[{'type':'script','id':2,'size':len(child),'sha256':h(child)}])
    catalog=json.dumps(cat).encode();ch=h(catalog)
    state.update(catalog_sha256=ch,active_script_id=1,active_code_sha256=h(root),active_size=len(root))
    inventory=[{'kind':'script','id':2,'resident':True,'view_id':2,'size':len(child),'sha256':h(child)}]
    digest=h((2).to_bytes(4,'little')+(2).to_bytes(4,'little')+b'\1');state['resource_table_sha256']=digest
    resources={'schema':'fdisbull-scumm-full-resources-1','catalog_sha256':ch,**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id')},'resources':inventory,'resource_table_sha256':digest}
    bank=load_full_scheduler_views(root_code=root,catalog_bytes=catalog,state=state,resources=resources,root_view_id=1,script_bytes={2:child})
    verbs['catalog_sha256']=ch
    state['verb_table_sha256']=verbs['verb_table_sha256']=h(vbt_bytes(verbs['rows'],2,2,3,ch,6,0))
    state['verb_complement_sha256']=verbs['verb_complement_sha256']=h(vcp_bytes(verbs['complement'],2,4,5,ch,0))
    def run(s=state,v=verbs,b=bank):return compose_verbs(catalog_bytes=catalog,state=s,verbs=v,bank=b)
    assert run()['rows'][1]['source']['view_id']==2
    for case in ('active_view','active_hash','root_id','child_bytes','child_view','resource_digest','source_injection','root_bool'):
        s=deepcopy(state);v=deepcopy(verbs);b=deepcopy(bank)
        if case=='active_view':s['view_id']=v['view_id']=2
        elif case=='active_hash':s['active_code_sha256']='0'*64
        elif case=='root_id':s['active_script_id']=2
        elif case=='child_bytes':b['sources'][('view',2)]['code']=b'Z\0'
        elif case=='child_view':b['script_views'][2]=3
        elif case=='resource_digest':b['resource_table_sha256']='0'*64
        elif case=='source_injection':b['sources'][('view',3)]={'code':b'Z'}
        else:b['sources'][('view',1)]['resource_id']=True
        with pytest.raises(SceneInputError):run(s,v,b)
