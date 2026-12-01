/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_same_load_events.h"
#include <string.h>
bool room_same_load_events(ScummTxnBatch *batch,const RoomOwnedContext *room,const RoomSameLoadPlan *p)
{
 if(!batch||!room||!p||!p->ready||p->owned_authority!=room||!room->actors||p->actor_authority!=room->actors||
    room->epoch!=p->owned_epoch||room->generation!=p->commit_generation||room->current.full_redraw!=p->after_full_redraw||
    room->actors->reset_epoch!=p->actor_reset_epoch||room->actors->room_generation!=p->actor_room_generation||
    !room->actors->room_context_known||room->actors->current_room!=p->actor_room||p->after_full_redraw!=1||
    p->scene_redraw_changed!=(p->before_full_redraw!=1)||batch->total==SIZE_MAX)return false;
 RoomOwnedContext prior=*room;prior.generation=p->owned_generation;prior.current.full_redraw=p->before_full_redraw;
 uint8_t snapshot[ROOM_OWNED_SNAPSHOT_SIZE];
 if(!room_owned_snapshot_encode(&prior,snapshot,sizeof snapshot)||memcmp(snapshot,p->snapshot,sizeof snapshot))return false;
 if(p->scene_redraw_changed){ScummChange change={.domain=SCUMM_CHANGE_ROOM,.field=SCUMM_ROOM_FULL_REDRAW,.subject=0,
   .before=p->before_full_redraw,.after=p->after_full_redraw};memcpy(change.source_sha256,room->catalog_sha256,65);(void)scumm_txn_change(batch,&change);}
 return true;
}
