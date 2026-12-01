/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_intrinsic_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool object_intrinsic_cpu_validate(const ObjectContextCallsite *c,ObjectVisualIntrinsicOperation op,void *opaque)
{
 const ObjectIntrinsicCpuCallsite *l=opaque;ScummInsn i;int32_t id;
 if(!c||!l||!l->full||!l->cpu||!l->request||!l->code||!l->full->object_context||
    !l->full->actor_enabled||!l->full->actor.state.room_context_known||!l->request->current_room_known||
    l->request->current_room!=l->full->actor.state.current_room||
    l->request->actor_room_generation!=l->full->actor.state.room_generation||
    c->version!=l->version||c->dialect!=l->dialect||c->old_bundle!=l->full->object_context->old_bundle||
    c->operation!=(op==OBJECT_VISUAL_INTRINSIC_ON?OI_SET_INTRINSIC_ON:OI_SET_INTRINSIC_OFF)||
    c->object_epoch!=l->full->object_context->epoch||c->pc!=l->cpu->pc||
    c->view_id!=l->full->view_id||c->slot!=l->full->active_slot||c->slot_generation!=l->full->active_generation||
    memcmp(c->code_sha256,l->full->active_code_sha256,65)||memcmp(c->catalog_sha256,l->full->object_context->catalog_sha256,65)||
    !scumm_full_decode(l->version,l->dialect,l->code,l->size,l->cpu->pc,l->full,&i)||i.count!=1||i.next!=c->next_pc||
    i.handler_id!=(op==OBJECT_VISUAL_INTRINSIC_ON?SCUMM_HANDLER_O2_SETSTATEINTRINSICON:SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF)||
    !scumm_full_resolve(l->version,l->full,&i.arg[0],&id))return false;
 return id==c->resolved_id&&id==l->request->object_id&&c->resolved_secondary==0;
}
