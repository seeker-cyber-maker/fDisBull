/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_animation.h"
/* Pinned ScummVM 38af1883 actor.cpp:482-491,2690-2757,2815-2855. */
static bool hash_ok(const char h[65]) {
    if(h[64])return false;
    for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
    return true;
}
ActorAnimationResult actor_animation_stop(ActorLogicState *s,const ActorAnimationRequest *q) {
    ActorAnimationResult r={.status=AA_INVALID};if(!s||!q)return r;r.request=*q;
    if(!s->actors || q->version<1 || q->version>2 || q->dialect!=ACTOR_LOGIC_CLASSIC ||
       q->animation<252 || q->animation>255 || q->actor_id<0 || (uint32_t)q->actor_id>=s->actor_count ||
       q->reset_epoch!=s->reset_epoch || q->source.kind!=3 || !q->source.source_id ||
       q->source.source_id>(1u<<29)-1 || !hash_ok(q->source.code_sha256) || !hash_ok(q->source.catalog_sha256))return r;
    ActorLogicActor *a=&s->actors[q->actor_id];
    if(a->generation!=q->actor_generation)return r;
    r.moving_before=r.moving_after=a->moving;
    /* Redirects 56..60 need the other frame fields to validate the assertion. */
    if(!q->stand_frame_known || (q->stand_frame>=56 && q->stand_frame<=60)) {
        r.status=AA_NEED_FRAME;return r;
    }
    if(q->stand_frame==0x3e)return r;
    if(a->costume && !s->room_context_known){r.status=AA_NEED_ROOM;return r;}
    if(a->costume && a->room==s->current_room){r.status=AA_NEED_COSTUME;return r;}
    if(!q->walk_script_known || q->walk_script){r.status=AA_NEED_WALK_SCRIPT;return r;}
    if(a->moving){a->moving=0;r.moving_after=0;r.status=AA_CHANGED;}
    else r.status=AA_UNCHANGED;
    return r;
}
