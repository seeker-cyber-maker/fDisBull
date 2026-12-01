"""Validate logical UI snapshot against its camera and runtime authorities."""
from copy import deepcopy
from hashlib import sha256
import json
import struct
from processor_scene import SceneInputError
from camera_composition import camera_bytes

def need(ok):
    if not ok:raise SceneInputError('invalid UI snapshot')
def integer(x,lo,hi):return type(x) is int and lo<=x<=hi

def ui_bytes(ui):
    need(type(ui) is dict and ui.get('classic_hidden_profile') is True and type(ui.get('background_needs_redraw')) is bool)
    need(all(integer(ui.get(k),0,(1<<64)-1) for k in ('ui_epoch','ui_generation')))
    count=ui.get('strip_count');start=ui.get('screen_start_strip');end=ui.get('screen_end_strip');dirty=ui.get('dirty_strips')
    need(integer(count,1,4096) and integer(start,0,count-1) and integer(end,start,count-1) and type(dirty) is list and len(dirty)==count and all(integer(x,0,1) for x in dirty))
    keys=('object_draw_queue_count','object_redraw_count','object_strip_redraw_count')
    need(all(integer(ui.get(k),0,(1<<32)-1) for k in keys) and integer(ui.get('mouse_over_box'),-128,127))
    return struct.pack('<BBBQQHHHIIIi',1,1,int(ui['background_needs_redraw']),ui['ui_epoch'],ui['ui_generation'],count,start,end,
                       *(ui[k] for k in keys),ui['mouse_over_box'])+bytes(dirty)

def compose_ui(*,catalog_bytes,state,ui,camera,runtime,bank):
    need(type(catalog_bytes) is bytes and all(type(x) is dict for x in (state,ui,camera,runtime,bank)))
    catalog=json.loads(catalog_bytes);ctx=catalog.get('ui_context');camctx=catalog.get('camera_context');ch=sha256(catalog_bytes).hexdigest()
    need(type(catalog.get('version')) is int and catalog['version'] in (0,1,2) and catalog.get('dialect')=='classic' and
         type(state.get('version')) is int and state['version']==catalog['version'] and state.get('dialect')=='classic' and
         type(ctx) is dict and ctx.get('classic_hidden_profile') is True and type(camctx) is dict and
         camera.get('schema')=='fdisbull-scumm-full-camera-1' and camera.get('catalog_sha256')==ch and
         state.get('catalog_sha256')==bank.get('catalog_sha256')==ui.get('catalog_sha256')==ch and
         ui.get('schema')=='fdisbull-scumm-full-ui-1' and runtime.get('schema')=='fdisbull-scumm-v2-runtime-1')
    need(all(type(state.get(k)) is int and type(ui.get(k)) is int and state[k]==ui[k] for k in
             ('epoch','control_generation','retired','pc','view_id','ui_epoch','ui_generation')))
    need(all(type(state.get(k)) is int and type(camera.get(k)) is int and state[k]==camera[k]
             for k in ('epoch','control_generation','retired','pc','view_id','camera_epoch')))
    need(camera.get('camera_sha256')==state.get('camera_sha256')==sha256(camera_bytes(camera)).hexdigest())
    need(ui['ui_epoch']==camera['camera_epoch'] and camctx.get('strip_count_known') is True and
         integer(camctx.get('strip_count'),1,4096) and integer(camera.get('screen_start_strip'),0,4095) and
         ui.get('screen_start_strip')==camera['screen_start_strip'] and
         ui.get('screen_end_strip')==camera['screen_start_strip']+camctx['strip_count']-1)
    control=runtime.get('control');need(type(control) is dict and integer(control.get('user_state'),0,255) and
                                        integer(control.get('camera_mode'),0,3) and control['camera_mode']==camera.get('mode'))
    raw=ui_bytes(ui);digest=sha256(raw).hexdigest();need(ui.get('ui_sha256')==state.get('ui_sha256')==digest)
    return {'schema':'fdisbull-scumm-ui-snapshot-1','ui':deepcopy(ui),'ui_sha256':digest,
            'live_user_state':control['user_state'],
            'qualification':'authored hidden capability; current user_state is live; no pixels or operation acknowledgement'}
