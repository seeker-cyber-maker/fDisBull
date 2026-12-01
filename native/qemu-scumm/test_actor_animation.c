/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_animation.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    ActorLogicActor actor[2]={{0}};ActorLogicState state={.actors=actor,.actor_count=2,.reset_epoch=4};
    ActorAnimationRequest q={.reset_epoch=4,.actor_generation=7,.version=2,.actor_id=1,.animation=252,
       .walk_script_known=true,.stand_frame_known=true,.stand_frame=3};
    q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=9;
    memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);
    actor[1].generation=7;actor[1].moving=5;actor[1].costume=1;
    ActorAnimationResult r=actor_animation_stop(&state,&q);
    assert(r.status==AA_NEED_ROOM && actor[1].moving==5 && r.request.source.slot_generation==9);
    state.room_context_known=true;state.current_room=2;actor[1].room=2;
    assert(actor_animation_stop(&state,&q).status==AA_NEED_COSTUME && actor[1].moving==5);
    actor[1].room=3;q.walk_script=8;
    assert(actor_animation_stop(&state,&q).status==AA_NEED_WALK_SCRIPT && actor[1].moving==5);
    q.walk_script=0;r=actor_animation_stop(&state,&q);
    assert(r.status==AA_CHANGED && r.moving_before==5 && r.moving_after==0 && actor[1].moving==0);
    assert(actor_animation_stop(&state,&q).status==AA_UNCHANGED);
    actor[1].moving=5;q.animation=508;
    assert(actor_animation_stop(&state,&q).status==AA_INVALID && actor[1].moving==5);
    q.animation=252;q.stand_frame=56;
    assert(actor_animation_stop(&state,&q).status==AA_NEED_FRAME && actor[1].moving==5);
    q.stand_frame=3;q.actor_generation=8;
    assert(actor_animation_stop(&state,&q).status==AA_INVALID && actor[1].moving==5);
    puts("actor animation tests passed");
}
