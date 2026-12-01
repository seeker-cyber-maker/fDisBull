/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "actor_v0_catalog.h"
static bool number(const QDict *d,const char *key,int64_t min,int64_t max,int64_t *out,Error **e) {
 QNum *n=qobject_to(QNum,qdict_get(d,key));
 if(!n||!qnum_get_try_int(n,out)||*out<min||*out>max){error_setg(e,"SCUMM_FULL: invalid v0 actor field %s",key);return false;}return true;
}
static bool boolean(const QDict *d,const char *key,bool *out,Error **e) {
 QBool *b=qobject_to(QBool,qdict_get(d,key));
 if(!b){error_setg(e,"SCUMM_FULL: invalid v0 actor boolean %s",key);return false;}*out=qbool_get_bool(b);return true;
}
static bool array(const QDict *d,const char *key,size_t count,unsigned width,bool sign,void *out,Error **e) {
 QList *list=qobject_to(QList,qdict_get(d,key));const QListEntry *entry;size_t i=0;
 if(!list||qlist_size(list)!=count){error_setg(e,"SCUMM_FULL: invalid v0 actor array %s",key);return false;}
 QLIST_FOREACH_ENTRY(list,entry){
  int64_t v;QNum *n=qobject_to(QNum,qlist_entry_obj(entry));
  int64_t min=sign?-128:0,max=sign?127:(width==1?255:65535);
  if(!n||!qnum_get_try_int(n,&v)||v<min||v>max){error_setg(e,"SCUMM_FULL: invalid v0 actor array value %s",key);return false;}
  if(width==2)((uint16_t *)out)[i]=v;else if(sign)((int8_t *)out)[i]=v;else ((uint8_t *)out)[i]=v;i++;
 }return true;
}
void actor_v0_catalog_free(ActorV0Context *c){if(c){g_free(c->current);g_free(c->initial);g_free(c);}}
bool actor_v0_catalog_admit(const QDict *ctx,const FullActor *actor,ActorV0Context **out,Error **errp) {
 ERRP_GUARD();ActorV0Context *staged=NULL;bool ok=false;
 if(!ctx||!actor||!actor->state.actors||actor->version!=0||actor->dialect!=ACTOR_LOGIC_CLASSIC||
    !actor->state.actor_count||actor->state.actor_count>256||!out){error_setg(errp,"SCUMM_FULL: invalid v0 actor context");return false;}
 QList *rows=qobject_to(QList,qdict_get(ctx,"v0_state"));
 if(!rows||qlist_size(rows)!=actor->state.actor_count){error_setg(errp,"SCUMM_FULL: invalid v0 actor rows");return false;}
 staged=g_new0(ActorV0Context,1);staged->count=actor->state.actor_count;
 staged->current=g_new0(ActorV0Extra,staged->count);staged->initial=g_new0(ActorV0Extra,staged->count);
 const QListEntry *entry;size_t i=0;QLIST_FOREACH_ENTRY(rows,entry) {
  QDict *row=qobject_to(QDict,qlist_entry_obj(entry));int64_t v;
  if(!row){error_setg(errp,"SCUMM_FULL: v0 actor row must be an object");goto done;}
  QDict *cost=qobject_to(QDict,qdict_get(row,"costume")),*walk=qobject_to(QDict,qdict_get(row,"walk"));
  if(!cost||!walk||!number(row,"id",0,255,&v,errp)){if(!*errp)error_setg(errp,"SCUMM_FULL: invalid v0 actor row");goto done;}
  if(v!=(int64_t)i){error_setg(errp,"SCUMM_FULL: v0 actor rows must be ordered");goto done;}
  ActorV0Extra *x=&staged->current[i];
  if(!boolean(cost,"needs_init",&x->costume.channels.needs_init,errp))goto done;
#define N(d,key,min,max,target) do{if(!number(d,key,min,max,&v,errp))goto done;target=v;}while(0)
  N(cost,"anim_counter",0,65535,x->costume.channels.anim_counter);N(cost,"sound_counter",0,255,x->costume.channels.sound_counter);
  N(cost,"sound_pos",0,255,x->costume.channels.sound_pos);N(cost,"stopped",0,65535,x->costume.channels.stopped);
  N(cost,"command",0,255,x->costume.command);N(cost,"new_command",0,255,x->costume.new_command);
  if(qdict_haskey(cost,"anim_repeat")) {
   if(!number(cost,"anim_repeat",-128,127,&v,errp))goto done;
   if(v!=actor->state.actors[i].anim_repeat){error_setg(errp,"SCUMM_FULL: v0 actor repeat mismatch");goto done;}
  }
  x->costume.anim_repeat=actor->state.actors[i].anim_repeat;N(walk,"index",0,16,x->walk.index);
#undef N
  if(!array(cost,"anim_type",16,1,false,x->costume.channels.anim_type,errp)||
     !array(cost,"current",16,2,false,x->costume.channels.current,errp)||!array(cost,"start",16,2,false,x->costume.channels.start,errp)||
     !array(cost,"end",16,2,false,x->costume.channels.end,errp)||!array(cost,"frame",16,2,false,x->costume.channels.frame,errp)||
     !array(cost,"repeat_new",8,1,true,x->costume.repeat_new,errp)||!array(walk,"queue",16,1,false,x->walk.queue,errp)||
     !boolean(walk,"new_box_entered",&x->walk.new_box_entered,errp))goto done;
  QList *flips=qobject_to(QList,qdict_get(cost,"flipped")),*history=qobject_to(QList,qdict_get(walk,"history"));
  if(!flips||qlist_size(flips)!=8||!history||qlist_size(history)>255){error_setg(errp,"SCUMM_FULL: invalid v0 actor lists");goto done;}
  const QListEntry *item;unsigned j=0;QLIST_FOREACH_ENTRY(flips,item){QBool *b=qobject_to(QBool,qlist_entry_obj(item));
   if(!b){error_setg(errp,"SCUMM_FULL: invalid v0 flip value");goto done;}x->costume.flipped[j++]=qbool_get_bool(b);}
  j=0;QLIST_FOREACH_ENTRY(history,item){QNum *n=qobject_to(QNum,qlist_entry_obj(item));uint64_t value;
   if(!n||!qnum_get_try_uint(n,&value)||value>255){error_setg(errp,"SCUMM_FULL: invalid v0 history value");goto done;}x->walk.history[j++]=value;}
  x->walk.history_count=j;staged->initial[i]=*x;i++;
 }
 *out=staged;staged=NULL;ok=true;
done:actor_v0_catalog_free(staged);return ok;
}
