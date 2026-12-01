/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_elevation_context.h"
#include "handler_registry.h"
#include <string.h>
/* script_v2.cpp:1312-1324; actor.h:189,309-317; actor.cpp:194. */
static bool hashok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
bool actor_elevation_init(ActorElevationContext *c,ActorLogicState *actors,uint8_t version,uint8_t dialect,const char hash[65],const int32_t *initial,size_t count,uint64_t epoch){
 if(!c||!actors||!actors->actors||version<1||version>2||dialect>2||!hashok(hash)||!initial||!count||count>ACTOR_ELEVATION_MAX||count!=actors->actor_count||!epoch)return false;
 ActorElevationContext n={.actors=actors,.count=count,.epoch=epoch,.version=version,.dialect=dialect};memcpy(n.current,initial,count*sizeof(*initial));memcpy(n.initial,initial,count*sizeof(*initial));memcpy(n.catalog_sha256,hash,65);*c=n;return true;
}
bool actor_elevation_reset(ActorElevationContext *c,uint64_t epoch){if(!c||!c->actors||epoch<=c->epoch||c->generation==UINT64_MAX)return false;memcpy(c->current,c->initial,c->count*sizeof(c->current[0]));c->epoch=epoch;c->generation++;return true;}
ActorElevationStatus actor_elevation_plan(const ActorElevationContext *c,const ActorElevationRequest *q,ActorElevationVerify verify,void *opaque,ActorElevationPlan *out){
 if(!c||!q||!out||!verify||!c->actors||!c->actors->actors||c->count!=c->actors->actor_count||!q->code||!q->code_size||q->set>1||q->source.kind!=3||!hashok(q->source.code_sha256)||!hashok(q->source.catalog_sha256)||!q->source.source_id||q->source.source_id>(UINT32_MAX>>3))return AE_INVALID;
 if(q->epoch!=c->epoch||q->generation!=c->generation||q->actor_epoch!=c->actors->reset_epoch||strcmp(q->source.catalog_sha256,c->catalog_sha256)||q->source.pc!=q->insn.pc||q->insn.fault||q->insn.pc>=q->code_size||q->insn.next>q->code_size||q->code[q->insn.pc]!=q->insn.opcode||!verify(q,opaque))return AE_STALE;
 if(q->insn.handler_id!=(q->set?SCUMM_HANDLER_O2_SETACTORELEVATION:SCUMM_HANDLER_O2_GETACTORELEVATION))return AE_INVALID;
 if(q->actor_id<0||(uint32_t)q->actor_id>=c->count)return AE_BAD_ACTOR;
 if(q->actor_generation!=c->actors->actors[q->actor_id].generation)return AE_STALE;
 ActorLogicActor local[ACTOR_ELEVATION_MAX];int32_t values[ACTOR_ELEVATION_MAX];memcpy(local,c->actors->actors,c->count*sizeof(*local));memcpy(values,c->current,c->count*sizeof(*values));ActorLogicState staged=*c->actors;staged.actors=local;
 ActorQueryResult r=actor_query(&staged,c->version,q->set?AQ_SET_ELEVATION:AQ_ELEVATION,q->actor_id,q->operand,values,c->count);
 if(r.status!=AQ_VALUE&&r.status!=AQ_CHANGED&&r.status!=AQ_UNCHANGED)return AE_INVALID;
 if(r.status==AQ_CHANGED&&c->generation==UINT64_MAX)return AE_CAPACITY;
 ActorElevationPlan p={.request=*q,.result=r,.actor_generation=q->actor_generation};*out=p;return AE_READY;
}
ActorElevationStatus actor_elevation_commit(ActorElevationContext *c,const ActorElevationRequest *q,ActorElevationVerify verify,void *opaque,const ActorElevationPlan *expected){
 if(!c||!q||!expected)return AE_INVALID;ActorElevationPlan p;ActorElevationStatus status=actor_elevation_plan(c,q,verify,opaque,&p);if(status!=AE_READY)return status;
 if(expected->request.code!=q->code||expected->request.code_size!=q->code_size||expected->request.epoch!=q->epoch||expected->request.generation!=q->generation||expected->request.actor_epoch!=q->actor_epoch||expected->request.actor_generation!=q->actor_generation||expected->request.actor_id!=q->actor_id||expected->request.operand!=q->operand||expected->request.set!=q->set||expected->request.source.source_id!=q->source.source_id||expected->request.source.pc!=q->source.pc||expected->request.source.slot!=q->source.slot||expected->request.source.slot_generation!=q->source.slot_generation||strcmp(expected->request.source.code_sha256,q->source.code_sha256)||expected->result.status!=p.result.status||expected->result.value!=p.result.value||expected->result.before!=p.result.before||expected->result.redraw_before!=p.result.redraw_before||expected->result.redraw_after!=p.result.redraw_after)return AE_STALE;
 if(p.result.status==AQ_CHANGED){c->current[q->actor_id]=p.result.value;c->actors->actors[q->actor_id].need_redraw=p.result.redraw_after;c->generation++;}return AE_READY;
}
bool actor_elevation_snapshot(const ActorElevationContext *c,uint8_t *out,size_t size){return c&&c->actors&&c->count==c->actors->actor_count&&actor_elevation_snapshot_encode(c->current,c->count,out,size);}
