/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_continuation.h"
#include <limits.h>
#include <string.h>
bool room_continuation_reserve(RoomContinuation *c,const RoomContinuationIdentity *i,RoomContinuationVerify verify,void *opaque){
 if(!c||!i||!verify||c->active||c->epoch!=i->epoch||c->next_id==UINT64_MAX||!verify(i,opaque))return false;
 RoomContinuationIdentity bound=*i;bound.id=c->next_id+1;c->next_id=bound.id;c->parent=bound;c->phase=ROOM_CONT_START;c->active=true;return true;
}
bool room_continuation_parent_valid(const RoomContinuation *c,RoomContinuationVerify verify,void *opaque){
 return c&&c->active&&c->parent.epoch==c->epoch&&c->parent.id==c->next_id&&verify&&verify(&c->parent,opaque);
}
bool room_continuation_reset(RoomContinuation *c,uint64_t epoch){if(!c||epoch<=c->epoch)return false;uint64_t next=c->next_id;memset(c,0,sizeof *c);c->epoch=epoch;c->next_id=next;return true;}
