import copy
from hashlib import sha256
import json
import pytest
from ui_composition import ui_bytes,compose_ui
from camera_composition import camera_bytes
from processor_scene import SceneInputError

def test_snapshot_camera_runtime_and_tamper():
    cat=json.dumps({'version':2,'dialect':'classic','ui_context':{'classic_hidden_profile':True},'camera_context':{'strip_count_known':True,'strip_count':2}}).encode();h=sha256(cat).hexdigest()
    ui={'schema':'fdisbull-scumm-full-ui-1','catalog_sha256':h,'epoch':1,'control_generation':2,'retired':3,'pc':4,'view_id':1,'ui_epoch':8,'ui_generation':9,'classic_hidden_profile':True,'background_needs_redraw':False,'strip_count':4,'screen_start_strip':1,'screen_end_strip':2,'object_draw_queue_count':0,'object_redraw_count':2,'object_strip_redraw_count':3,'mouse_over_box':-1,'dirty_strips':[0,1,0,1]}
    digest=sha256(ui_bytes(ui)).hexdigest();ui['ui_sha256']=digest
    state={k:ui[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','ui_epoch','ui_generation','ui_sha256')};state.update(camera_epoch=8,version=2,dialect='classic')
    camera={k:state[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','camera_epoch')};camera.update(schema='fdisbull-scumm-full-camera-1',screen_start_strip=1,mode=2,current_x=8,destination_x=16,left_trigger=1,right_trigger=2,follow_actor=0,moving_to_actor=0,generation=2)
    camera['camera_sha256']=sha256(camera_bytes(camera)).hexdigest();state['camera_sha256']=camera['camera_sha256']
    runtime={'schema':'fdisbull-scumm-v2-runtime-1','control':{'user_state':0,'camera_mode':2}};bank={'catalog_sha256':h}
    assert len(ui_bytes(ui))==45
    assert compose_ui(catalog_bytes=cat,state=state,ui=ui,camera=camera,runtime=runtime,bank=bank)['ui_sha256']==digest
    for key,value in [('mouse_over_box',0),('mouse_over_box',128),('mouse_over_box',-129),('screen_end_strip',3),('ui_epoch',9),('ui_generation',True),('dirty_strips',[0,0,0,1])]:
        bad=copy.deepcopy(ui);bad[key]=value
        with pytest.raises(SceneInputError):compose_ui(catalog_bytes=cat,state=state,ui=bad,camera=camera,runtime=runtime,bank=bank)
    bad=copy.deepcopy(camera);bad['screen_start_strip']=0
    with pytest.raises(SceneInputError):compose_ui(catalog_bytes=cat,state=state,ui=ui,camera=bad,runtime=runtime,bank=bank)


def test_rejects_nonclassic_and_invalid_version():
    # The validator checks profile before accepting otherwise hash-consistent input.
    from ui_composition import compose_ui
    for version,dialect in ((True,'classic'),(3,'classic'),(2,'nes')):
        cat=json.dumps({'version':version,'dialect':dialect,'ui_context':{'classic_hidden_profile':True},'camera_context':{}}).encode()
        h=sha256(cat).hexdigest();state={'version':version,'dialect':dialect,'catalog_sha256':h}
        with pytest.raises(SceneInputError):compose_ui(catalog_bytes=cat,state=state,ui={},camera={},runtime={},bank={'catalog_sha256':h})
