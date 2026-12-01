/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "actor_costume_catalog.h"

static bool number(const QDict *d,const char *name,uint64_t max,uint64_t *out,Error **e) {
 QNum *n=qobject_to(QNum,qdict_get(d,name));
 if(!n||!qnum_get_try_uint(n,out)||*out>max){error_setg(e,"SCUMM_FULL: invalid costume field %s",name);return false;}
 return true;
}
static bool array16(const QDict *d,const char *name,uint16_t *out,Error **e) {
 QList *list=qobject_to(QList,qdict_get(d,name));const QListEntry *entry;unsigned i=0;
 if(!list||qlist_size(list)!=16){error_setg(e,"SCUMM_FULL: invalid costume array %s",name);return false;}
 QLIST_FOREACH_ENTRY(list,entry){uint64_t v;QNum *n=qobject_to(QNum,qlist_entry_obj(entry));
  if(!n||!qnum_get_try_uint(n,&v)||v>65535){error_setg(e,"SCUMM_FULL: invalid costume array value %s",name);return false;}
  out[i++]=v;
 }return true;
}
static bool array8(const QDict *d,const char *name,uint8_t *out,Error **e) {
 QList *list=qobject_to(QList,qdict_get(d,name));const QListEntry *entry;unsigned i=0;
 if(!list||qlist_size(list)!=16){error_setg(e,"SCUMM_FULL: invalid costume array %s",name);return false;}
 QLIST_FOREACH_ENTRY(list,entry){uint64_t v;QNum *n=qobject_to(QNum,qlist_entry_obj(entry));
  if(!n||!qnum_get_try_uint(n,&v)||v>255){error_setg(e,"SCUMM_FULL: invalid costume array value %s",name);return false;}
  out[i++]=v;
 }return true;
}
void actor_costume_catalog_free(ActorCostumeContext *c){if(c){g_free(c->current);g_free(c->initial);g_free(c);}}
bool actor_costume_catalog_admit(const QDict *ctx,const FullActor *actor,const uint16_t *palette,
 size_t palette_values,ActorCostumeContext **out,Error **errp) {
 ERRP_GUARD();ActorCostumeContext *staged=NULL;bool ok=false;
 if(!ctx||!actor||!actor->state.actors||!out||actor->snapshot_version!=2||!actor->state.actor_count||
    actor->state.actor_count>256||!palette||palette_values!=actor->state.actor_count*256) {
  error_setg(errp,"SCUMM_FULL: costume state requires actor snapshot v2 and palette");return false;
 }
 QBool *feature=qobject_to(QBool,qdict_get(ctx,"old_bundle_no_new_costumes"));
 QList *rows=qobject_to(QList,qdict_get(ctx,"costume_state"));
 if(!feature||!qbool_get_bool(feature)||!rows||qlist_size(rows)!=actor->state.actor_count){
  error_setg(errp,"SCUMM_FULL: invalid old-bundle costume state");return false;
 }
 staged=g_new0(ActorCostumeContext,1);staged->count=actor->state.actor_count;
 staged->old_bundle_no_new_costumes=true;staged->current=g_new0(ActorCostumeLive,staged->count);
 staged->initial=g_new0(ActorCostumeLive,staged->count);const QListEntry *entry;size_t i=0;
 QLIST_FOREACH_ENTRY(rows,entry) {
  QDict *row=qobject_to(QDict,qlist_entry_obj(entry));uint64_t v;
  if(!row){error_setg(errp,"SCUMM_FULL: costume row must be an object");goto done;}
  ActorCostumeLive *x=&staged->current[i];QBool *init=qobject_to(QBool,qdict_get(row,"needs_init"));
  if(!init||!number(row,"id",255,&v,errp)) {if(!*errp)error_setg(errp,"SCUMM_FULL: invalid costume needs_init");goto done;}
  if(v!=i){error_setg(errp,"SCUMM_FULL: costume rows must be ordered");goto done;}x->data.needs_init=qbool_get_bool(init);
#define N(field,max,dest) do{if(!number(row,field,max,&v,errp))goto done;dest=v;}while(0)
  N("anim_counter",65535,x->data.anim_counter);N("sound_counter",255,x->data.sound_counter);
  N("sound_pos",255,x->data.sound_pos);N("stopped",65535,x->data.stopped);
  N("anim_progress",255,x->anim_progress);N("frame_byte",255,x->frame_byte);
#undef N
  if(!array8(row,"anim_type",x->data.anim_type,errp)||!array16(row,"current",x->data.current,errp)||
     !array16(row,"start",x->data.start,errp)||!array16(row,"end",x->data.end,errp)||
     !array16(row,"frame",x->data.frame,errp))goto done;
  staged->initial[i]=*x;i++;
 }
 *out=staged;staged=NULL;ok=true;
done:actor_costume_catalog_free(staged);return ok;
}
size_t actor_costume_live_snapshot_size(size_t count){return count>UINT32_MAX||count>(SIZE_MAX-4)/153?0:4+153*count;}
bool actor_costume_live_snapshot_encode(const ActorCostumeLive *rows,size_t count,uint8_t *out,size_t size) {
 size_t need=actor_costume_live_snapshot_size(count);if(!need||!out||(count&&!rows)||size<need)return false;
 for(unsigned j=0;j<4;j++)out[j]=(uint8_t)((uint32_t)count>>(8*j));
 for(size_t i=0;i<count;i++){
  uint8_t data[155];if(!actor_costume_snapshot_encode(&rows[i].data,1,data,sizeof data))return false;
  memcpy(out+4+153*i,data+4,151);out[4+153*i+151]=rows[i].anim_progress;out[4+153*i+152]=rows[i].frame_byte;
 }return true;
}
