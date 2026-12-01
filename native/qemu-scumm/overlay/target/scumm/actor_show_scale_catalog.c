/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "actor_show_scale_catalog.h"
void actor_show_scale_catalog_free(ActorShowScaleContext *c){if(c){g_free(c->current);g_free(c->initial);g_free(c);}}
bool actor_show_scale_catalog_admit(const QDict *ctx,const ActorCostumeContext *costumes,ActorShowScaleContext **out,Error **errp){
 ERRP_GUARD();ActorShowScaleContext *s=NULL;bool ok=false;
 if(!ctx||!costumes||!costumes->current||!costumes->count||costumes->count>256||!out){error_setg(errp,"SCUMM_FULL: show scale requires costume state");return false;}
 QList *rows=qobject_to(QList,qdict_get(ctx,"show_scale"));if(!rows||qlist_size(rows)!=costumes->count){error_setg(errp,"SCUMM_FULL: invalid show scale rows");return false;}
 s=g_new0(ActorShowScaleContext,1);s->count=costumes->count;s->current=g_new0(ActorShowScale,s->count);s->initial=g_new0(ActorShowScale,s->count);
 const QListEntry *e;size_t i=0;QLIST_FOREACH_ENTRY(rows,e){QDict *r=qobject_to(QDict,qlist_entry_obj(e));uint64_t id,x,y;
 QNum *a=r?qobject_to(QNum,qdict_get(r,"id")):NULL,*b=r?qobject_to(QNum,qdict_get(r,"scale_x")):NULL,*c=r?qobject_to(QNum,qdict_get(r,"scale_y")):NULL;
 if(!a||!b||!c||!qnum_get_try_uint(a,&id)||id!=i||!qnum_get_try_uint(b,&x)||x>255||!qnum_get_try_uint(c,&y)||y>255){error_setg(errp,"SCUMM_FULL: invalid show scale row");goto done;}
 s->current[i]=(ActorShowScale){x,y};s->initial[i]=s->current[i];i++;}
 *out=s;s=NULL;ok=true;done:actor_show_scale_catalog_free(s);return ok;
}
size_t actor_show_scale_snapshot_size(size_t n){return n>256?0:4+2*n;}
bool actor_show_scale_snapshot_encode(const ActorShowScale *a,size_t n,uint8_t *out,size_t size){size_t len=actor_show_scale_snapshot_size(n);if(!len||!out||size<len||(n&&!a))return false;for(unsigned i=0;i<4;i++)out[i]=(uint8_t)(n>>(8*i));for(size_t i=0;i<n;i++){out[4+2*i]=a[i].x;out[5+2*i]=a[i].y;}return true;}
