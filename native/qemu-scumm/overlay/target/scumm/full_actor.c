/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_actor.h"
#include <string.h>

static bool hash_ok(const char *h) {
    if(h[64])return false;
    for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
    return true;
}
bool full_actor_init(FullActor *out,const FullActorConfig *c,ActorLogicActor *current,
                     ActorLogicActor *initial,size_t capacity) {
    if(!out||!c||c->version>2||(unsigned)c->dialect>ACTOR_LOGIC_C64||(unsigned)c->game>FULL_ACTOR_OTHER||
       (c->snapshot_version>2)||!hash_ok(c->catalog_sha256)||!c->count||c->count>256||capacity<c->count||!current||!initial||
       current==initial||!c->entries||(c->maniac_v2_demo&&(c->version!=2||c->game!=FULL_ACTOR_MANIAC)))return false;
    for(size_t i=0;i<c->count;i++)
        if(c->entries[i].id!=i||c->entries[i].actor.facing>=360||c->entries[i].actor.target_facing>=360||
           ((c->snapshot_version==0||c->snapshot_version==1)&&c->entries[i].actor.costume>255))
            return false;
    for(size_t i=0;i<c->count;i++)current[i]=initial[i]=c->entries[i].actor;
    FullActor actor={0};actor.state.actors=current;actor.state.actor_count=c->count;
    actor.state.room_context_known=c->room_known;actor.state.current_room=c->current_room;
    actor.state.ego_context_known=c->ego_known;actor.state.ego_actor=c->ego_actor;
    actor.state.default_talk_color=c->default_talk_color;actor.state.ego_positioned=c->ego_positioned;
    actor.initial=initial;actor.capacity=capacity;actor.version=c->version;actor.dialect=c->dialect;
    actor.game=c->game;actor.maniac_v2_demo=c->maniac_v2_demo;actor.snapshot_version=c->snapshot_version?c->snapshot_version:1;memcpy(actor.catalog_sha256,c->catalog_sha256,65);
    actor.initial_room_known=c->room_known;actor.initial_room=c->current_room;
    actor.initial_ego_known=c->ego_known;actor.initial_ego=c->ego_actor;
    actor.initial_default_talk_color=c->default_talk_color;actor.initial_ego_positioned=c->ego_positioned;
    *out=actor;return true;
}
bool full_actor_reset(FullActor *a,uint64_t epoch) {
    if(!a||!a->state.actors||!a->initial||a->capacity<a->state.actor_count||epoch<=a->state.reset_epoch)return false;
    memcpy(a->state.actors,a->initial,a->state.actor_count*sizeof(*a->initial));
    if(!actor_logic_reset_pending(&a->state,epoch))return false;
    a->state.room_context_known=a->initial_room_known;a->state.current_room=a->initial_room;
    a->state.ego_context_known=a->initial_ego_known;a->state.ego_actor=a->initial_ego;
    a->state.default_talk_color=a->initial_default_talk_color;
    a->state.ego_positioned=a->initial_ego_positioned;
    a->state.room_generation=0;memset(a->state.room_sha256,0,sizeof(a->state.room_sha256));
    a->state.geometry_min_x=a->state.geometry_min_y=a->state.geometry_max_x=a->state.geometry_max_y=0;
    a->state.box_count=0;return true;
}
ActorLogicStatus full_actor_apply(FullActor *a,const FullActorRequest *request,ActorLogicResult *out) {
    if(!a||!request||!out||!a->state.actors||!request->source_size||request->source_size>65536||
       request->actor.source.pc>=request->source_size||request->actor.source.kind!=3||
       strcmp(request->actor.source.catalog_sha256,a->catalog_sha256)||
       request->actor.version!=a->version||request->actor.dialect!=a->dialect||
       request->actor.reset_epoch!=a->state.reset_epoch)return ACTOR_LOGIC_INVALID;
    ActorLogicRequest q=request->actor;q.game_profile_known=true;
    q.maniac_v2_demo=a->maniac_v2_demo;q.zak_game=a->game==FULL_ACTOR_ZAK;
    return actor_logic_apply(&a->state,&q,out);
}
size_t full_actor_snapshot_size(const FullActor *a) {
    if(!a||!a->state.actors||!a->state.actor_count||a->state.actor_count>256)return 0;
    return 12+40*a->state.actor_count;
}
static void le(uint8_t **p,uint64_t value,unsigned n){for(unsigned i=0;i<n;i++){*(*p)++=(uint8_t)value;value>>=8;}}
bool full_actor_snapshot_encode(const FullActor *a,uint8_t *out,size_t capacity) {
    size_t size=full_actor_snapshot_size(a);if(!size||!out||capacity<size)return false;
    uint8_t *p=out;le(&p,1,1);le(&p,a->version,1);le(&p,a->dialect,1);le(&p,a->state.actor_count,2);
    le(&p,a->state.room_context_known,1);le(&p,a->state.current_room,1);le(&p,a->state.ego_context_known,1);
    le(&p,a->state.ego_actor,2);le(&p,a->state.default_talk_color,1);le(&p,a->state.ego_positioned,1);
    for(size_t i=0;i<a->state.actor_count;i++){
        const ActorLogicActor *x=&a->state.actors[i];le(&p,i,2);le(&p,x->sound,2);
        le(&p,x->talk_color,1);le(&p,x->speaking,1);le(&p,(uint8_t)x->anim_repeat,1);
        le(&p,(uint16_t)x->x,2);le(&p,(uint16_t)x->y,2);le(&p,x->facing,2);le(&p,x->target_facing,2);
        le(&p,x->room,1);le(&p,x->moving,1);le(&p,x->costume,1);
        le(&p,x->visible,1);le(&p,x->ignore_turns,1);le(&p,x->need_redraw,1);le(&p,x->generation,8);
        le(&p,x->walkbox,1);le(&p,x->walk_dest_box,1);le(&p,x->walk_current_box,1);
        le(&p,(uint16_t)x->walk_dest_x,2);le(&p,(uint16_t)x->walk_dest_y,2);
        le(&p,(uint16_t)x->walk_dest_dir,2);le(&p,(uint16_t)x->walk_point3_x,2);
    }
    return (size_t)(p-out)==size;
}
