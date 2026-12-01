/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_same_load.h"
#include <limits.h>
#include <string.h>

static bool hash_ok(const char *s) {
 if(!s || s[64]!='\0') return false;
 for(unsigned i=0;i<64;i++)
  if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f'))) return false;
 return true;
}

static bool request_valid(const RoomSameLoadRequest *r) {
 return r && r->version>=1 && r->version<=2 &&
  r->dialect==ACTOR_LOGIC_CLASSIC &&
  r->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK &&
  hash_ok(r->source.catalog_sha256) && hash_ok(r->source.code_sha256) &&
  r->source.source_view_id>0 && r->source.source_view_id<=(UINT32_MAX>>3);
}

static bool request_equal(const RoomSameLoadRequest *a,const RoomSameLoadRequest *b) {
 return a && b && a->resolved_target==b->resolved_target &&
  a->version==b->version && a->dialect==b->dialect && a->profile==b->profile &&
  a->source.epoch==b->source.epoch && a->source.generation==b->source.generation &&
  a->source.actor_epoch==b->source.actor_epoch &&
  a->source.room_generation==b->source.room_generation &&
  a->source.slot_generation==b->source.slot_generation &&
  a->source.source_view_id==b->source.source_view_id && a->source.pc==b->source.pc &&
  a->source.slot==b->source.slot && a->source.expected_room==b->source.expected_room &&
  strcmp(a->source.catalog_sha256,b->source.catalog_sha256)==0 &&
  strcmp(a->source.code_sha256,b->source.code_sha256)==0;
}

static RoomSameLoadStatus prepare(const RoomSameLoadRequest *r,
 const ActorLogicState *actors,const RoomOwnedContext *owned,
 RoomSameLoadVerify verify,void *opaque,RoomSameLoadPlan *out) {
 RoomSameLoadPlan p={0};
 if(!request_valid(r) || !verify || !out) return ROOM_SAME_LOAD_INVALID;
 /* Validate the canonical same-dispatch source before consulting mutable state. */
 if(!verify(r,actors,owned,opaque)) return ROOM_SAME_LOAD_STALE;
 if(!actors) return ROOM_SAME_LOAD_NEEDS_ACTOR;
 if(!actors->room_context_known) return ROOM_SAME_LOAD_NEEDS_ROOM_AUTHORITY;
 if(r->source.actor_epoch!=actors->reset_epoch ||
    r->source.room_generation!=actors->room_generation ||
    r->source.expected_room!=actors->current_room)
  return ROOM_SAME_LOAD_STALE;

 /* Source compares the full resolved int to the live room before any owned
  * room-state work. Unequal targets remain a transition dependency. */
 if(r->resolved_target!=(int32_t)actors->current_room)
  return ROOM_SAME_LOAD_TRANSITION_REQUIRED;
 if(!owned) return ROOM_SAME_LOAD_NEEDS_ROOM_CONTEXT;
 if(owned->actors!=actors || owned->version!=r->version ||
    owned->profile!=r->profile || owned->epoch!=r->source.epoch ||
    owned->generation!=r->source.generation ||
    strcmp(owned->catalog_sha256,r->source.catalog_sha256)!=0)
  return ROOM_SAME_LOAD_STALE;
 if(owned->generation==UINT64_MAX) return ROOM_SAME_LOAD_CAPACITY;
 if(!room_owned_snapshot_encode(owned,p.snapshot,sizeof p.snapshot))
  return ROOM_SAME_LOAD_INVALID;

 p.request=*r;
 p.actor_authority=actors;
 p.owned_authority=owned;
 p.actor_room=actors->current_room;
 p.actor_reset_epoch=actors->reset_epoch;
 p.actor_room_generation=actors->room_generation;
 p.owned_epoch=owned->epoch;
 p.owned_generation=owned->generation;
 p.commit_generation=owned->generation+1;
 p.before_full_redraw=owned->current.full_redraw;
 p.after_full_redraw=1;
 p.scene_redraw_changed=(uint8_t)(p.before_full_redraw!=1);
 p.ready=1;
 *out=p;
 return ROOM_SAME_LOAD_READY;
}

static bool same_plan(const RoomSameLoadPlan *a,const RoomSameLoadPlan *b) {
 return a && b && a->ready==1 && b->ready==1 &&
  request_equal(&a->request,&b->request) && a->actor_authority==b->actor_authority &&
  a->owned_authority==b->owned_authority &&
  a->actor_room==b->actor_room && a->actor_reset_epoch==b->actor_reset_epoch &&
  a->actor_room_generation==b->actor_room_generation &&
  a->owned_epoch==b->owned_epoch && a->owned_generation==b->owned_generation &&
  a->commit_generation==b->commit_generation &&
  a->before_full_redraw==b->before_full_redraw &&
  a->after_full_redraw==b->after_full_redraw &&
  a->scene_redraw_changed==b->scene_redraw_changed &&
  memcmp(a->snapshot,b->snapshot,sizeof a->snapshot)==0;
}

RoomSameLoadStatus room_same_load_stage(const RoomSameLoadRequest *r,
 const ActorLogicState *actors,const RoomOwnedContext *owned,
 RoomSameLoadVerify verify,void *opaque,RoomSameLoadPlan *out) {
 if(!out) return ROOM_SAME_LOAD_INVALID;
 RoomSameLoadPlan candidate;
 RoomSameLoadStatus status=prepare(r,actors,owned,verify,opaque,&candidate);
 if(status==ROOM_SAME_LOAD_READY) *out=candidate;
 return status;
}

RoomSameLoadStatus room_same_load_replan(const RoomSameLoadPlan *staged,
 const RoomSameLoadRequest *r,const ActorLogicState *actors,
 const RoomOwnedContext *owned,RoomSameLoadVerify verify,void *opaque,
 RoomSameLoadPlan *out) {
 if(!staged || !staged->ready || !out) return ROOM_SAME_LOAD_INVALID;
 RoomSameLoadPlan candidate;
 RoomSameLoadStatus status=prepare(r,actors,owned,verify,opaque,&candidate);
 if(status!=ROOM_SAME_LOAD_READY) return status;
 if(!same_plan(staged,&candidate)) return ROOM_SAME_LOAD_STALE;
 *out=candidate;
 return ROOM_SAME_LOAD_READY;
}

RoomSameLoadStatus room_same_load_commit(const RoomSameLoadPlan *staged,
 const RoomSameLoadRequest *r,const ActorLogicState *actors,
 RoomOwnedContext *owned,RoomSameLoadVerify verify,void *opaque,
 uint8_t *scene_redraw_changed) {
 if(scene_redraw_changed) *scene_redraw_changed=0;
 if(!staged || !staged->ready || !owned) return ROOM_SAME_LOAD_INVALID;
 RoomSameLoadPlan candidate;
 RoomSameLoadStatus status=prepare(r,actors,owned,verify,opaque,&candidate);
 if(status!=ROOM_SAME_LOAD_READY) return status;
 if(!same_plan(staged,&candidate)) return ROOM_SAME_LOAD_STALE;
 /* This reproduces only the same-room SMALL_HEADER assignment. */
 owned->current.full_redraw=1;
 owned->generation=candidate.commit_generation;
 if(scene_redraw_changed) *scene_redraw_changed=candidate.scene_redraw_changed;
 return ROOM_SAME_LOAD_READY;
}
