"""Bind an admitted camera snapshot to its catalog and exact checkpoint."""
from copy import deepcopy
from hashlib import sha256
import json
import struct
from processor_scene import SceneInputError

def need(ok):
    if not ok: raise SceneInputError('invalid camera snapshot')
def integer(x,lo,hi):return type(x) is int and lo<=x<=hi

def camera_bytes(camera):
    need(type(camera) is dict and integer(camera.get('camera_epoch'),0,(1<<64)-1))
    keys=('current_x','destination_x','screen_start_strip','left_trigger','right_trigger')
    need(all(integer(camera.get(k),-2147483648,2147483647) for k in keys))
    need(all(integer(camera[k],-32768,32767) for k in keys[:2]))
    need(integer(camera.get('mode'),0,3) and integer(camera.get('follow_actor'),0,255) and
         integer(camera.get('moving_to_actor'),0,1) and integer(camera.get('generation'),0,(1<<64)-1))
    return struct.pack('<BQiiiiiBBBQ',1,camera['camera_epoch'],*(camera[k] for k in keys),
                       camera['mode'],camera['follow_actor'],camera['moving_to_actor'],camera['generation'])

def compose_camera(*,catalog_bytes,state,camera,bank,runtime=None):
    need(type(catalog_bytes) is bytes and type(state) is dict and type(camera) is dict and type(bank) is dict)
    catalog=json.loads(catalog_bytes);digest=sha256(catalog_bytes).hexdigest();ctx=catalog.get('camera_context')
    need(type(ctx) is dict and type(catalog.get('version')) is int and catalog['version'] in (0,1,2) and
         catalog.get('dialect')=='classic' and state.get('version')==catalog['version'] and state.get('dialect')=='classic' and
         bank.get('catalog_sha256')==state.get('catalog_sha256')==camera.get('catalog_sha256')==digest and
         camera.get('schema')=='fdisbull-scumm-full-camera-1')
    need(all(type(state.get(k)) is int and type(camera.get(k)) is int and state[k]==camera[k]
             for k in ('epoch','control_generation','retired','pc','view_id','camera_epoch')))
    if runtime is not None:
        need(type(runtime) is dict and runtime.get('schema')=='fdisbull-scumm-v2-runtime-1' and
             type(runtime.get('control')) is dict and type(runtime['control'].get('camera_mode')) is int and
             runtime['control']['camera_mode']==camera.get('mode'))
    raw=camera_bytes(camera);h=sha256(raw).hexdigest()
    need(camera.get('camera_sha256')==state.get('camera_sha256')==h)
    return {'schema':'fdisbull-scumm-camera-snapshot-1','camera':deepcopy(camera),'camera_sha256':h,
            'qualification':'catalog-authored camera state; room and actor inputs require separately bound runtime context'}
