import copy
import hashlib
import json
import pytest
from object_context_composition import object_context_bytes,compose_object_context
from events3_composition import SceneInputError

@pytest.mark.parametrize('version',(1,2))
def test_snapshot_semantics_and_binding(version):
    src={'version':version,'dialect':0,'old_bundle':True,'resource_kind':1,'resource_id':2,'view_id':1<<29,'generation':1,'source_local_slot':1,'offset':4,'size':13,
         'resource_sha256':'a'*64,'span_sha256':'b'*64}
    catalog=json.dumps({'object_context':{'schema':'fdisbull-scumm-object-context-1','version':version,'dialect':'classic','initial_epoch':9,'old_bundle':True,'global_object_count':2,'inventory_ids':[],
        'room_sources':[{'version':version,'dialect':0,'old_bundle':True,'resource_kind':1,'resource_id':2,'view_id':1<<29,'generation':1,'resource_sha256':'a'*64,'local_slot_count':2,'local_slots_complete':True,'local_slot_occupied':[1,0]}],
        'rows':[{'object_id':1,'object_kind':0,'bytes_available':True,'source':src}]}}).encode();ch=hashlib.sha256(catalog).hexdigest()
    rows=[{'copy_kind':0,'object_id':1,'object_kind':0,'slot':1,'local_present':True,'floating':False,'bytes_available':True,
           'source_kind':1,'source_id':2,'source_view_id':1<<29,'source_generation':1,'source_offset':4,'source_size':13,
           'source_local_slot':1,'source_version':version,'source_dialect':0,'source_old_bundle':1,'source_sha256':'a'*64,'span_sha256':'b'*64,'copy_sha256':'c'*64,'class_bits':7,'preposition_byte':160}]
    objects=[{'id':0,'owner':0,'state':0},{'id':1,'owner':15,'state':3}]
    context={'schema':'fdisbull-scumm-full-object-context-1','snapshot_version':3,'old_bundle':True,'occupancy_basis':'authored_initial_model','catalog_sha256':ch,'version':version,'dialect':'classic',
             'epoch':1,'control_generation':2,'retired':3,'pc':4,'view_id':1,'object_epoch':9,'mutation_generation':5,
             'global_object_count':2,'inventory_count':0,'inventory_ids':[],'local_complete':True,'inventory_complete':True,'rows':rows}
    digest=hashlib.sha256(object_context_bytes(context,objects)).hexdigest();context['object_context_sha256']=digest
    state={k:context[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','object_context_sha256')};state['status']=3
    packet={'source':{'catalog_sha256':ch,'view_id':1},'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status')},'scaffold':{'objects':objects}}
    bank={'catalog_sha256':ch,'version':version,'dialect':'classic','resource_context':{(1,2):{'view_id':1<<29,'view_generation':1,'sha256':'a'*64,'size':32}}}
    assert compose_object_context(catalog_bytes=catalog,state=state,object_context=context,bank=bank,object_snapshot=packet)['rows'][0]['class_bits']==7
    for key,value in [('class_bits',8),('preposition_byte',161),('source_local_slot',2),('copy_sha256','d'*64),('slot',True)]:
        bad=copy.deepcopy(context);bad['rows'][0][key]=value
        with pytest.raises(SceneInputError):compose_object_context(catalog_bytes=catalog,state=state,object_context=bad,bank=bank,object_snapshot=packet)
    bad=copy.deepcopy(context);bad['rows'][0]['source_version']=3-version
    changed=hashlib.sha256(object_context_bytes(bad,objects)).hexdigest();bad['object_context_sha256']=changed
    with pytest.raises(SceneInputError):compose_object_context(catalog_bytes=catalog,state=dict(state,object_context_sha256=changed),object_context=bad,bank=bank,object_snapshot=packet)
    bad=copy.deepcopy(context);bad['rows'][0]['source_local_slot']=2
    changed=hashlib.sha256(object_context_bytes(bad,objects)).hexdigest();bad['object_context_sha256']=changed
    with pytest.raises(SceneInputError):compose_object_context(catalog_bytes=catalog,state=dict(state,object_context_sha256=changed),object_context=bad,bank=bank,object_snapshot=packet)
    wrong=copy.deepcopy(context);wrong['rows'][0]['object_id']=2
    bad_digest=hashlib.sha256(object_context_bytes(wrong,objects)).hexdigest();wrong['object_context_sha256']=bad_digest
    with pytest.raises(SceneInputError):compose_object_context(catalog_bytes=catalog,state=dict(state,object_context_sha256=bad_digest),object_context=wrong,bank=bank,object_snapshot=packet)
    mutated=copy.deepcopy(context);mutated['rows'][0]['preposition_byte']=192;mutated['rows'][0]['copy_sha256']='d'*64;mutated['mutation_generation']=6
    changed=hashlib.sha256(object_context_bytes(mutated,objects)).hexdigest();mutated['object_context_sha256']=changed
    assert compose_object_context(catalog_bytes=catalog,state=dict(state,object_context_sha256=changed),object_context=mutated,bank=bank,object_snapshot=packet)['rows'][0]['preposition_byte']==192
    reset=copy.deepcopy(context);reset['object_epoch']=10;reset['mutation_generation']=0
    reset_hash=hashlib.sha256(object_context_bytes(reset,objects)).hexdigest();reset['object_context_sha256']=reset_hash
    assert compose_object_context(catalog_bytes=catalog,state=dict(state,object_context_sha256=reset_hash),object_context=reset,bank=bank,object_snapshot=packet)['rows'][0]['preposition_byte']==160
    stale=copy.deepcopy(packet);stale['checkpoint']['retired']=2
    with pytest.raises(SceneInputError):compose_object_context(catalog_bytes=catalog,state=state,object_context=context,bank=bank,object_snapshot=stale)

def test_logical_selection_and_unknown_coverage():
    from object_context_composition import logical_objects
    def row(copy_kind,slot,byte,floating=False):
        return {'copy_kind':copy_kind,'object_id':1,'object_kind':0,'slot':slot,'local_present':copy_kind==0,
                'floating':floating,'bytes_available':True,'class_bits':byte,'preposition_byte':byte,
                'source_sha256':'a'*64,'copy_sha256':'b'*64,'source_local_slot':slot}
    objects=[{'id':0,'owner':0,'state':0},{'id':1,'owner':15,'state':3}]
    snap={'version':2,'local_complete':True,'inventory_complete':True,'inventory_ids':[1,1],
          'rows':[row(0,1,32),row(0,3,96,True),row(1,0,64),row(1,1,128)]}
    item=next(x for x in logical_objects(snap,objects) if x['object_id']==1)
    assert (item['location'],item['slot'],item['preposition'])==('floating',3,3)
    objects[1]['owner']=7
    item=next(x for x in logical_objects(snap,objects) if x['object_id']==1)
    assert (item['location'],item['slot'],item['preposition'])==('inventory',0,2)
    snap['version']=0;objects[1]['owner']=15
    item=next(x for x in logical_objects(snap,objects) if x['object_id']==1)
    assert item['preposition'] is None
    snap['version']=2;objects[1]['owner']=7
    snap['inventory_complete']=False
    item=next(x for x in logical_objects(snap,objects) if x['object_id']==1)
    assert item['location']=='unknown' and item['source'] is None
