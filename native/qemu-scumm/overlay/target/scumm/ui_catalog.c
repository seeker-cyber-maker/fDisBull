/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "ui_catalog.h"
static bool num(const QDict *d,const char *k,int64_t lo,int64_t hi,int64_t *v,Error **errp){QNum *n=qobject_to(QNum,qdict_get(d,k));if(!n||!qnum_get_try_int(n,v)||*v<lo||*v>hi){error_setg(errp,"SCUMM_FULL: invalid UI %s",k);return false;}return true;}
void scumm_ui_catalog_free(ScummUIContext *c){if(c){object_inventory_headless_ui_free(&c->ui);g_free(c);}}
bool scumm_ui_catalog_admit(const QDict *d,unsigned version,unsigned dialect,uint64_t epoch,const ScummCameraContext *camera,const char hash[65],ScummUIContext **out,Error **errp){
 ERRP_GUARD();if(!d||!out||!hash||!camera||memcmp(camera->catalog_sha256,hash,65)||version>2||dialect!=0){error_setg(errp,"SCUMM_FULL: invalid UI profile");return false;}
 for(unsigned i=0;i<64;i++)if(!((hash[i]>='0'&&hash[i]<='9')||(hash[i]>='a'&&hash[i]<='f'))){error_setg(errp,"SCUMM_FULL: invalid UI catalog hash");return false;}if(hash[64]){error_setg(errp,"SCUMM_FULL: invalid UI catalog hash");return false;}
 QBool *hidden=qobject_to(QBool,qdict_get(d,"classic_hidden_profile")),*background=qobject_to(QBool,qdict_get(d,"background_needs_redraw"));
 if(!hidden||!qbool_get_bool(hidden)||!background){error_setg(errp,"SCUMM_FULL: invalid UI flags");return false;}
 int64_t count,start,end,queue,redraw,strip_redraw,mouse;
 if(!num(d,"strip_count",1,4096,&count,errp)||!num(d,"screen_start_strip",0,count-1,&start,errp)||!num(d,"screen_end_strip",start,count-1,&end,errp)||
 !num(d,"object_draw_queue_count",0,UINT32_MAX,&queue,errp)||!num(d,"object_redraw_count",0,UINT32_MAX,&redraw,errp)||
 !num(d,"object_strip_redraw_count",0,UINT32_MAX,&strip_redraw,errp)||!num(d,"mouse_over_box",INT8_MIN,INT8_MAX,&mouse,errp))return false;
 QList *list=qobject_to(QList,qdict_get(d,"dirty_strips"));if(!list||qlist_size(list)!=(size_t)count){error_setg(errp,"SCUMM_FULL: invalid UI dirty strips");return false;}
 g_autofree uint8_t *dirty=g_new(uint8_t,count);const QListEntry *e;size_t i=0;QLIST_FOREACH_ENTRY(list,e){QNum *n=qobject_to(QNum,qlist_entry_obj(e));int64_t x;if(!n||!qnum_get_try_int(n,&x)||x<0||x>1){error_setg(errp,"SCUMM_FULL: invalid UI dirty strip");return false;}dirty[i++]=x;}
 ScummUIContext *c=g_new0(ScummUIContext,1);ObjectInventoryHeadlessStatus status=object_inventory_headless_ui_init(&c->ui,epoch,count,start,end,dirty,queue,redraw,strip_redraw,qbool_get_bool(background),mouse);
 if(status!=OIHH_READY){scumm_ui_catalog_free(c);error_setg(errp,"SCUMM_FULL: UI initialization failed");return false;}
 c->classic_hidden_profile=true;memcpy(c->catalog_sha256,hash,65);
 if(!scumm_ui_viewport_matches(c,camera)){scumm_ui_catalog_free(c);error_setg(errp,"SCUMM_FULL: UI viewport camera mismatch");return false;}
 *out=c;return true;
}
