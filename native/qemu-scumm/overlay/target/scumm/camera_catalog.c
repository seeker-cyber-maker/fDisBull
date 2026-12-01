/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qnum.h"
#include "camera_catalog.h"
static bool number(const QDict *d,const char *key,int64_t lo,int64_t hi,int64_t *v,Error **errp){QNum *n=qobject_to(QNum,qdict_get(d,key));if(!n||!qnum_get_try_int(n,v)||*v<lo||*v>hi){error_setg(errp,"SCUMM_FULL: invalid camera %s",key);return false;}return true;}
static bool boolean(const QDict *d,const char *key,bool *v,Error **errp){QBool *b=qobject_to(QBool,qdict_get(d,key));if(!b){error_setg(errp,"SCUMM_FULL: invalid camera %s",key);return false;}*v=qbool_get_bool(b);return true;}
void scumm_camera_catalog_free(ScummCameraContext *c){g_free(c);}
bool scumm_camera_catalog_admit(const QDict *d,unsigned version,unsigned dialect,uint64_t epoch,uint32_t variables,const char hash[65],ScummCameraContext **out,Error **errp){
 ERRP_GUARD();if(!d||!out||!hash||version>2||dialect!=0){error_setg(errp,"SCUMM_FULL: camera profile requires classic v0-v2");return false;}
 ScummCameraContext *c=g_new0(ScummCameraContext,1);int64_t v;
#define N(k,lo,hi,dst) do{if(!number(d,k,lo,hi,&v,errp))goto bad;dst=v;}while(0)
#define B(k,dst) do{if(!boolean(d,k,&dst,errp))goto bad;}while(0)
 N("current_x",INT16_MIN,INT16_MAX,c->current.current_x);N("destination_x",INT16_MIN,INT16_MAX,c->current.destination_x);
 N("screen_start_strip",INT32_MIN,INT32_MAX,c->current.screen_start_strip);N("left_trigger",INT32_MIN,INT32_MAX,c->current.left_trigger);N("right_trigger",INT32_MIN,INT32_MAX,c->current.right_trigger);
 N("mode",0,SCUMM_CAMERA_PAN,c->current.mode);N("follow_actor",0,255,c->current.follow_actor);N("moving_to_actor",0,1,c->current.moving_to_actor);
 N("screen_width",0,INT32_MAX,c->profile.screen_width);N("room_width",0,INT32_MAX,c->profile.room_width);N("strip_count",0,INT32_MAX,c->profile.strip_count);N("room_id",0,255,c->profile.room_id);
 B("room_known",c->profile.room_known);B("trigger_known",c->profile.trigger_known);B("strip_known",c->profile.strip_known);B("strip_count_known",c->profile.strip_count_known);B("snap_scroll",c->profile.snap_scroll);
 N("room_generation",0,INT64_MAX,c->profile.room_generation);
 c->bindings=(ScummCameraBindings){.position=2,.minimum=version?23:-1,.maximum=version?24:-1,.fast=-1,.scroll_script=-1};
 c->initial=c->current;c->reset_epoch=epoch;memcpy(c->catalog_sha256,hash,65);
 if(!scumm_camera_context_validate(c,variables)){error_setg(errp,"SCUMM_FULL: invalid camera catalog binding");goto bad;}
 *out=c;return true;
bad:scumm_camera_catalog_free(c);return false;
#undef N
#undef B
}
