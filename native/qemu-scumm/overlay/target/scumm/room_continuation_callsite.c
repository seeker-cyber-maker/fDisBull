/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_continuation_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool room_continuation_cpu_verify(const RoomContinuationIdentity *p,void *opaque){
 const RoomContinuationCpu *l=opaque;const ScummCodeView *v;const uint8_t *body;ScummInsn insn;
 if(!p||!l||!l->full||!l->cpu||!l->full->live_scheduler||!l->full->live_view_registry)return false;
 const ScummFullState *f=l->full;const ScummScheduler *sched=f->live_scheduler;
 if(p->epoch!=f->service_epoch||p->version!=l->version||p->dialect!=l->dialect||p->parent_slot>=sched->slot_capacity||p->parent_slot>=SCUMM_SCHED_MAX_SLOTS||
    !(v=scumm_view_get(f->live_view_registry,p->parent_view))||!v->resource||v->resource->version!=p->version||v->resource->dialect!=p->dialect||
    v->resource->kind!=p->resource_kind||v->resource->id!=p->resource_id||v->resource->size!=p->resource_size||v->source_kind!=p->source_kind||v->object_kind!=p->object_kind||v->object_id!=p->object_id||v->entry_id!=p->entry_id||v->body_offset!=p->body_offset||v->body_size!=p->body_size||
    memcmp(v->resource->sha256,p->resource_sha256,65)||memcmp(v->body_sha256,p->body_sha256,65)||
    !scumm_view_read(v,0,v->body_size,&body)||p->parent_pc>=v->body_size||v->body_size-p->parent_pc<2||memcmp(body+p->parent_pc,p->bytes,2))return false;
 const ScummSchedSlot *slot=&sched->slots[p->parent_slot];
 uint32_t script_view=p->parent_script==f->root_script_id?1:0;
 if(!script_view)for(uint32_t n=0;n<f->resource_count;n++)if(f->resources[n].source.id==p->parent_script){script_view=f->resources[n].view_id;break;}
 if(p->parent_scope!=SCUMM_SCOPE_GLOBAL||script_view!=p->parent_view)return false;
 if(slot->status!=SCUMM_SLOT_RUNNABLE||slot->pc!=p->parent_pc||slot->starts!=p->parent_generation||slot->script_id!=p->parent_script||slot->scope!=p->parent_scope||slot->owner_id!=p->parent_owner||slot->room_id!=p->parent_room)return false;
 if(!scumm_full_decode(p->version,p->dialect,body,v->body_size,p->parent_pc,f,&insn)||insn.handler_id!=SCUMM_HANDLER_O5_LOADROOM||insn.size!=2||insn.count!=1||insn.opcode!=p->opcode||insn.next!=p->parent_next)return false;
 if(l->beginning){int32_t target;const RoomOwnedContext *room=f->room_owned_context;
  if(!l->code||l->code!=body||l->size!=v->body_size||l->cpu->pc!=p->parent_pc||l->cpu->retired!=p->parent_retired||f->view_id!=p->parent_view||memcmp(f->active_code_sha256,p->body_sha256,65)||f->active_slot!=p->parent_slot||f->active_generation!=p->parent_generation||f->active_script!=p->parent_script||
     !room||p->version!=2||p->dialect!=0||p->room_profile!=ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC||room->actors!=&f->actor.state||room->profile!=p->room_profile||room->epoch!=p->room_epoch||room->generation!=p->room_generation_owned||memcmp(room->catalog_sha256,p->catalog_sha256,65)||
     !f->actor_enabled||!f->actor.state.room_context_known||f->actor.state.reset_epoch!=p->actor_epoch||f->actor.state.room_generation!=p->room_generation||
     !scumm_full_resolve(p->version,f,&insn.arg[0],&target)||target!=p->target||target==(int32_t)f->actor.state.current_room)return false;
 }else if(slot->pc!=p->parent_pc)return false;
 return true;
}
bool room_continuation_capture(const RoomContinuationCpu *l,RoomContinuationIdentity *out){
 if(!l||!out||!l->beginning||!l->full||!l->cpu||!l->full->live_view_registry||!l->full->live_scheduler||!l->full->room_owned_context)return false;
 const ScummFullState *f=l->full;const ScummCodeView *v=scumm_view_get(f->live_view_registry,f->view_id);ScummInsn insn;int32_t target;
 if(!v||!v->resource||f->active_slot>=f->live_scheduler->slot_capacity||f->active_slot>=SCUMM_SCHED_MAX_SLOTS||!l->code||l->cpu->pc>=l->size||l->size-l->cpu->pc<2||!scumm_full_decode(l->version,l->dialect,l->code,l->size,l->cpu->pc,f,&insn)||!scumm_full_resolve(l->version,f,&insn.arg[0],&target))return false;
 const ScummSchedSlot *slot=&f->live_scheduler->slots[f->active_slot];const RoomOwnedContext *room=f->room_owned_context;
 RoomContinuationIdentity p={.epoch=f->service_epoch,.parent_generation=f->active_generation,.parent_retired=l->cpu->retired,.actor_epoch=f->actor.state.reset_epoch,.room_generation=f->actor.state.room_generation,.room_epoch=room->epoch,.room_generation_owned=room->generation,.parent_slot=f->active_slot,.parent_script=f->active_script,.parent_view=f->view_id,.parent_pc=l->cpu->pc,.parent_next=insn.next,.resource_id=v->resource->id,.resource_size=v->resource->size,.body_offset=v->body_offset,.body_size=v->body_size,.entry_id=v->entry_id,.object_id=v->object_id,.parent_owner=slot->owner_id,.parent_room=slot->room_id,.target=target,.version=l->version,.dialect=l->dialect,.room_profile=room->profile,.parent_scope=slot->scope,.resource_kind=v->resource->kind,.source_kind=v->source_kind,.object_kind=v->object_kind,.opcode=insn.opcode};
 memcpy(p.bytes,l->code+l->cpu->pc,2);memcpy(p.resource_sha256,v->resource->sha256,65);memcpy(p.body_sha256,v->body_sha256,65);memcpy(p.catalog_sha256,room->catalog_sha256,65);
 if(!room_continuation_cpu_verify(&p,(void *)l))return false;*out=p;return true;
}
