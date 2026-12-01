import copy
import hashlib
import json
import pytest
from camera_composition import camera_bytes,compose_camera
from processor_scene import SceneInputError

def test_camera_snapshot_binding_and_tamper():
    catalog=json.dumps({'version':1,'dialect':'classic','camera_context':{}}).encode();ch=hashlib.sha256(catalog).hexdigest()
    camera=dict(schema='fdisbull-scumm-full-camera-1',catalog_sha256=ch,epoch=1,control_generation=2,retired=3,pc=4,view_id=1,camera_epoch=7,current_x=120,destination_x=300,screen_start_strip=-4,left_trigger=10,right_trigger=30,mode=3,follow_actor=1,moving_to_actor=1,generation=2)
    digest=hashlib.sha256(camera_bytes(camera)).hexdigest();camera['camera_sha256']=digest
    state={k:camera[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','camera_epoch','camera_sha256')};state.update(version=1,dialect='classic')
    bank={'catalog_sha256':ch}
    runtime={'schema':'fdisbull-scumm-v2-runtime-1','control':{'camera_mode':3}}
    assert compose_camera(catalog_bytes=catalog,state=state,camera=camera,bank=bank,runtime=runtime)['camera_sha256']==digest
    runtime['control']['camera_mode']=2
    with pytest.raises(SceneInputError):compose_camera(catalog_bytes=catalog,state=state,camera=camera,bank=bank,runtime=runtime)
    assert len(camera_bytes(camera))==40
    assert compose_camera(catalog_bytes=catalog,state=state,camera=camera,bank=bank)['camera_sha256']==digest
    for key,value in [('current_x',121),('generation',3),('camera_epoch',8),('mode',True),('camera_sha256','0'*64)]:
        bad=copy.deepcopy(camera);bad[key]=value
        with pytest.raises(SceneInputError):compose_camera(catalog_bytes=catalog,state=state,camera=bad,bank=bank)
