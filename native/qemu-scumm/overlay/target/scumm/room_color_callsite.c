/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_color_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool room_color_cpu_validate(const RoomColorRequest *q,void *opaque){
 const RoomColorCpuCallsite *l=opaque;ScummInsn i;int32_t a,b;
 if(!q||!l||!l->full||!l->cpu||!l->room||!l->code||l->version!=l->room->version||l->dialect!=ACTOR_LOGIC_CLASSIC||!l->full->actor_enabled||l->room->actors!=&l->full->actor.state||
 l->cpu->pc!=q->source.pc||q->source.source_view_id!=l->full->view_id||q->source.slot!=l->full->active_slot||q->source.slot_generation!=l->full->active_generation||memcmp(q->source.code_sha256,l->full->active_code_sha256,65)||memcmp(q->source.catalog_sha256,l->room->catalog_sha256,65)||
 !scumm_full_decode(l->version,l->dialect,l->code,l->size,l->cpu->pc,l->full,&i)||i.handler_id!=SCUMM_HANDLER_O2_ROOMOPS||i.count!=3||i.arg[2].kind!=S_IMM||i.arg[2].width!=1||i.arg[2].value!=q->selector||!scumm_full_resolve(l->version,l->full,&i.arg[0],&a)||!scumm_full_resolve(l->version,l->full,&i.arg[1],&b))return false;
 return q->a==a&&q->b==b;
}
RoomColorStatus room_color_commit(RoomOwnedContext *c,const RoomColorRequest *q,const RoomColorCpuCallsite *live,const RoomColorPlan *expected){
 if(!c||!q||!live||!expected||live->room!=c)return ROOM_COLOR_INVALID;
 RoomColorPlan p;RoomColorStatus s=room_color_plan(c,q,room_color_cpu_validate,(void *)live,&p);if(s!=ROOM_COLOR_OK)return s;
 const RoomColorRequest *e=&expected->request;
 if(e->a!=q->a||e->b!=q->b||e->selector!=q->selector||e->source.epoch!=q->source.epoch||e->source.generation!=q->source.generation||e->source.actor_epoch!=q->source.actor_epoch||e->source.room_generation!=q->source.room_generation||e->source.slot_generation!=q->source.slot_generation||e->source.source_view_id!=q->source.source_view_id||e->source.pc!=q->source.pc||e->source.slot!=q->source.slot||e->source.expected_room!=q->source.expected_room||memcmp(e->source.catalog_sha256,q->source.catalog_sha256,65)||memcmp(e->source.code_sha256,q->source.code_sha256,65))return ROOM_COLOR_STALE;
 uint8_t actual[ROOM_OWNED_SNAPSHOT_SIZE],prior[ROOM_OWNED_SNAPSHOT_SIZE];RoomOwnedContext copy=*c;copy.current=expected->before;
 if(!room_owned_snapshot_encode(c,actual,sizeof actual)||!room_owned_snapshot_encode(&copy,prior,sizeof prior)||memcmp(actual,prior,sizeof actual))return ROOM_COLOR_STALE;
 if((q->selector&31u)==2){c->current=p.after;c->generation++;}
 return ROOM_COLOR_OK;
}
