/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_same_load_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool room_same_load_cpu_validate(const RoomSameLoadRequest *q,const ActorLogicState *actors,const RoomOwnedContext *room,void *opaque)
{
 const RoomSameLoadCpuCallsite *l=opaque;ScummInsn i;int32_t target;const uint8_t *bound;const ScummCodeView *view;
 if(!q||!l||!l->full||!l->cpu||!l->code||!actors||!room||
    !l->full->actor_enabled||actors!=&l->full->actor.state||room!=l->full->room_owned_context||room->actors!=actors||
    !(view=scumm_view_get(l->full->live_view_registry,q->source.source_view_id))||!view->resource||
    view->resource->version!=l->version||view->resource->dialect!=l->dialect||view->body_size!=l->size||
    memcmp(view->body_sha256,q->source.code_sha256,65)||!scumm_view_read(view,0,l->size,&bound)||bound!=l->code||
    q->version!=l->version||q->dialect!=l->dialect||q->profile!=room->profile||
    l->cpu->pc!=q->source.pc||q->source.source_view_id!=l->full->view_id||
    q->source.slot!=l->full->active_slot||q->source.slot_generation!=l->full->active_generation||
    memcmp(q->source.code_sha256,l->full->active_code_sha256,65)||memcmp(q->source.catalog_sha256,room->catalog_sha256,65)||
    !scumm_full_decode(l->version,l->dialect,l->code,l->size,l->cpu->pc,l->full,&i)||
    i.handler_id!=SCUMM_HANDLER_O5_LOADROOM||i.count!=1||!scumm_full_resolve(l->version,l->full,&i.arg[0],&target))return false;
 return target==q->resolved_target;
}
