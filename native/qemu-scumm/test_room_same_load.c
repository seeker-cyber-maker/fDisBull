/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_same_load.h"
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>

typedef struct VerifyControl { bool allow; unsigned calls; } VerifyControl;

static bool verify_callsite(const RoomSameLoadRequest *r,const ActorLogicState *actors,
 const RoomOwnedContext *owned,void *opaque) {
 VerifyControl *v=(VerifyControl *)opaque;
 assert(r);
 v->calls++;
 if(!v->allow || r->source.source_view_id!=17 || r->source.pc!=9 || r->source.slot!=0 ||
    strcmp(r->source.code_sha256,"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")!=0)
  return false;
 if(owned && owned->actors!=actors) return false;
 return true;
}

static void fill_hash(char out[65],char ch) { memset(out,ch,64);out[64]=0; }

static RoomSameLoadRequest request_for(const ActorLogicState *a,const RoomOwnedContext *c,int32_t target) {
 RoomSameLoadRequest r={0};
 r.version=1;r.dialect=ACTOR_LOGIC_CLASSIC;
 r.profile=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK;
 r.resolved_target=target;
 r.source.epoch=c?c->epoch:1;r.source.generation=c?c->generation:0;
 r.source.actor_epoch=a?a->reset_epoch:0;r.source.room_generation=a?a->room_generation:0;
 r.source.source_view_id=17;r.source.pc=9;r.source.slot=0;r.source.slot_generation=0;
 r.source.expected_room=a?a->current_room:0;
 fill_hash(r.source.catalog_sha256,'b');fill_hash(r.source.code_sha256,'a');
 return r;
}

static RoomOwnedContext room_for(const ActorLogicState *a,uint8_t full_redraw) {
 RoomOwnedState initial={0};initial.full_redraw=full_redraw;
 RoomOwnedContext c;
 char hash[65];fill_hash(hash,'b');
 assert(room_owned_init(&c,1,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,
     hash,a,&initial,1));
 return c;
}

static RoomOwnedContext room_for_version(const ActorLogicState *a,uint8_t full_redraw,uint8_t version) {
 RoomOwnedState initial={0};initial.full_redraw=full_redraw;
 RoomOwnedContext c;char hash[65];fill_hash(hash,'b');
 assert(room_owned_init(&c,version,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,
     hash,a,&initial,1));return c;
}

static void same_room_zero(void) {
 ActorLogicState a={.room_context_known=true,.current_room=0,.reset_epoch=2,.room_generation=3};
 RoomOwnedContext c=room_for(&a,0);RoomSameLoadRequest r=request_for(&a,&c,0);
 VerifyControl v={.allow=true};RoomSameLoadPlan p={0},fresh={0};uint8_t changed=99;
 RoomOwnedContext expected_context=c;uint8_t expected_snapshot[ROOM_OWNED_SNAPSHOT_SIZE];
 uint8_t actual_snapshot[ROOM_OWNED_SNAPSHOT_SIZE];
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 assert(c.current.full_redraw==0 && c.generation==0 && p.scene_redraw_changed==1);
 assert(room_same_load_replan(&p,&r,&a,&c,verify_callsite,&v,&fresh)==ROOM_SAME_LOAD_READY);
 assert(v.calls==2 && fresh.scene_redraw_changed==1);
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_READY);
 assert(v.calls==3 && c.current.full_redraw==1 && c.generation==1 && changed==1);
 expected_context.current.full_redraw=1;expected_context.generation=1;
 assert(room_owned_snapshot_encode(&expected_context,expected_snapshot,sizeof expected_snapshot));
 assert(room_owned_snapshot_encode(&c,actual_snapshot,sizeof actual_snapshot));
 assert(memcmp(expected_snapshot,actual_snapshot,sizeof actual_snapshot)==0);
}

static void equal_nonzero_and_already_redraw(void) {
 ActorLogicState a={.room_context_known=true,.current_room=5,.reset_epoch=9,.room_generation=12};
 RoomOwnedContext c=room_for(&a,1);RoomSameLoadRequest r=request_for(&a,&c,5);
 VerifyControl v={.allow=true};RoomSameLoadPlan p;uint8_t changed=99;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 assert(p.scene_redraw_changed==0 && c.generation==0);
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_READY);
 assert(changed==0 && c.current.full_redraw==1 && c.generation==1);
}

static void precedence_and_full_signed_target(void) {
 ActorLogicState a={.room_context_known=true,.current_room=0,.reset_epoch=2,.room_generation=3};
 VerifyControl v={.allow=true};RoomSameLoadPlan p;RoomSameLoadRequest r=request_for(&a,NULL,-1);
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_TRANSITION_REQUIRED);
 r.resolved_target=65536;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_TRANSITION_REQUIRED);
 r.resolved_target=65538;a.current_room=2;r.source.expected_room=2;
 r.source.room_generation=a.room_generation;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_TRANSITION_REQUIRED);
 a.current_room=0;r.source.expected_room=0;r.resolved_target=INT32_MIN;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_TRANSITION_REQUIRED);
 r.resolved_target=INT32_MAX;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_TRANSITION_REQUIRED);
 r.resolved_target=0;
 assert(room_same_load_stage(&r,NULL,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_NEEDS_ACTOR);
 a.room_context_known=false;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_NEEDS_ROOM_AUTHORITY);
 a.room_context_known=true;
 assert(room_same_load_stage(&r,&a,NULL,verify_callsite,&v,&p)==ROOM_SAME_LOAD_NEEDS_ROOM_CONTEXT);
}

static void profile_and_byte_boundary(void) {
 ActorLogicState a={.room_context_known=true,.current_room=255,.reset_epoch=4,.room_generation=8};
 RoomOwnedContext c=room_for_version(&a,0,2);RoomSameLoadRequest r=request_for(&a,&c,255);
 r.version=2;VerifyControl v={.allow=true};RoomSameLoadPlan p;uint8_t changed;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_READY);
 assert(c.current.full_redraw==1 && c.generation==1 && changed==1);
 r.version=3;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_INVALID);
 r.version=2;r.dialect=ACTOR_LOGIC_NES;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_INVALID);
 r.dialect=ACTOR_LOGIC_CLASSIC;r.profile++;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_INVALID);
}

static void source_and_live_snapshot_revalidation(void) {
 ActorLogicState a={.room_context_known=true,.current_room=2,.reset_epoch=4,.room_generation=8};
 RoomOwnedContext c=room_for(&a,0);RoomSameLoadRequest r=request_for(&a,&c,2);
 VerifyControl v={.allow=true};RoomSameLoadPlan p,fresh;uint8_t changed;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 a.room_generation++;
 assert(room_same_load_replan(&p,&r,&a,&c,verify_callsite,&v,&fresh)==ROOM_SAME_LOAD_STALE);
 a.room_generation--;
 c.current.room_resource=3;
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_STALE);
 c.current.room_resource=0;
 v.allow=false;
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_STALE);
 assert(c.current.full_redraw==0 && c.generation==0);
}

static void both_epoch_and_source_mutations(void) {
 ActorLogicState a={.room_context_known=true,.current_room=2,.reset_epoch=4,.room_generation=8};
 RoomOwnedContext c=room_for(&a,0);RoomSameLoadRequest r=request_for(&a,&c,2);
 VerifyControl v={.allow=true};RoomSameLoadPlan p;uint8_t changed=99;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 a.reset_epoch++;
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_STALE);
 assert(changed==0 && c.current.full_redraw==0 && c.generation==0);
 a.reset_epoch--;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 c.epoch++;
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_STALE);
 assert(changed==0 && c.current.full_redraw==0 && c.generation==0);
 c.epoch--;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 r.source.pc++;
 assert(room_same_load_commit(&p,&r,&a,&c,verify_callsite,&v,&changed)==ROOM_SAME_LOAD_STALE);
 assert(changed==0 && c.current.full_redraw==0 && c.generation==0);
}

static void context_identity_and_capacity(void) {
 ActorLogicState a={.room_context_known=true,.current_room=2,.reset_epoch=4,.room_generation=8};
 RoomOwnedContext c=room_for(&a,0),other=room_for(&a,0);
 RoomSameLoadRequest r=request_for(&a,&c,2);VerifyControl v={.allow=true};RoomSameLoadPlan p,fresh;
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_READY);
 assert(room_same_load_replan(&p,&r,&a,&other,verify_callsite,&v,&fresh)==ROOM_SAME_LOAD_STALE);
 c.generation=UINT64_MAX;r=request_for(&a,&c,2);
 assert(room_same_load_stage(&r,&a,&c,verify_callsite,&v,&p)==ROOM_SAME_LOAD_CAPACITY);
}

int main(void) {
 same_room_zero();equal_nonzero_and_already_redraw();
 precedence_and_full_signed_target();profile_and_byte_boundary();
 source_and_live_snapshot_revalidation();both_epoch_and_source_mutations();
 context_identity_and_capacity();puts("same-room load assertions passed");return 0;
}
