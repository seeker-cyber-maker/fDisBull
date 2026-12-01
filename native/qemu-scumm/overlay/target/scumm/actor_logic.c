/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_logic.h"
#include <string.h>

/* Pinned ScummVM v2.9.0: script_v2.cpp:710-750,1083-1115;
 * script_v0.cpp:703-737; actor.cpp:482-491,1577-1610,1674-1688,
 * 850-899,1726-1780,2815-2868,4361-4404; util.cpp:50-53.
 * No asset loader, geometry or tick loop is modeled. */
static bool valid_hash(const char *hash) {
    for (unsigned i=0;i<64;i++)
        if (!((hash[i]>='0' && hash[i]<='9') || (hash[i]>='a' && hash[i]<='f'))) return false;
    return hash[64]=='\0';
}
static bool same_source(const ActorLogicSource *a,const ActorLogicSource *b) {
    return a->kind==b->kind && a->source_id==b->source_id && a->pc==b->pc &&
           a->slot==b->slot && a->slot_generation==b->slot_generation &&
           !strcmp(a->code_sha256,b->code_sha256) &&
           (a->kind!=3 || !strcmp(a->catalog_sha256,b->catalog_sha256));
}
static bool actor_matches_request(const ActorLogicActor *a,const ActorGeometryRequest *p) {
    return a->generation==p->actor_generation && a->room==p->room && a->x==p->actor_x && a->y==p->actor_y &&
           a->moving==p->actor_moving && a->walkbox==p->actor_walkbox && a->walk_dest_x==p->prior_dest_x &&
           a->walk_dest_y==p->prior_dest_y && a->walk_dest_dir==p->prior_dest_dir &&
           a->walk_dest_box==p->prior_dest_box && a->walk_current_box==p->prior_current_box &&
           a->walk_point3_x==p->prior_point3_x;
}
ActorLogicStatus actor_logic_apply(ActorLogicState *s, const ActorLogicRequest *q, ActorLogicResult *out) {
    ActorLogicResult r={0}; ActorLogicActor *a; uint8_t *byte=NULL; ActorLogicField field=ACTOR_FIELD_SOUND;
    if (!s || !q || !out || q->version>2 || (unsigned)q->dialect>ACTOR_LOGIC_C64 ||
        (unsigned)q->op>ACTOR_LOGIC_FACE ||
        (q->version==0 && q->op==ACTOR_LOGIC_ANIMATE && (q->extra<0 || q->extra>255)) ||
        s->actor_count>256 || (s->actor_count && !s->actors) || q->source.kind>3 ||
        !valid_hash(q->source.code_sha256) || (q->source.kind==3 &&
        (!q->source.source_id || q->source.source_id>=(1u<<29) || !valid_hash(q->source.catalog_sha256))))
        return ACTOR_LOGIC_INVALID;
    r.source=q->source; r.version=q->version; r.dialect=q->dialect; r.op=q->op;
    r.actor_id=q->actor_id; r.value=q->value; r.extra=q->extra;
    r.request_id=q->request_id;r.reset_epoch=q->reset_epoch;
    if (s->geometry_pending) {
        const ActorGeometryRequest *p=&s->geometry_request;
        if (q->op!=ACTOR_LOGIC_WALK || q->actor_id!=p->actor_id || q->value!=p->input_x ||
            q->extra!=p->input_y || q->request_id!=p->request_id || q->reset_epoch!=p->epoch ||
            q->version!=p->version || q->dialect!=p->dialect || !same_source(&q->source,&p->source) ||
            s->reset_epoch!=p->epoch || !s->room_context_known || s->current_room!=p->room ||
            s->room_generation!=p->room_generation || !valid_hash(s->room_sha256) ||
            strcmp(s->room_sha256,p->room_sha256) || !s->actors || p->actor_id>=s->actor_count ||
            !actor_matches_request(&s->actors[p->actor_id],p) ||
            s->geometry_min_x!=p->min_x || s->geometry_min_y!=p->min_y ||
            s->geometry_max_x!=p->max_x || s->geometry_max_y!=p->max_y || s->box_count!=p->box_count)
            return ACTOR_LOGIC_INVALID;
        r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_GEOMETRY;*out=r;return r.status;
    }
    if (q->dialect!=ACTOR_LOGIC_CLASSIC) {r.status=ACTOR_LOGIC_PENDING; r.needs=ACTOR_NEEDS_DIALECT; *out=r; return r.status;}
    /* Zak v1 script 115 remaps actor 249 to ego before dereferencing. */
    if (q->op==ACTOR_LOGIC_WALK && q->version==1 && q->actor_id==249) {
        r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_GAME_PROFILE;*out=r;return r.status;
    }
    if (q->actor_id<0 || (size_t)q->actor_id>=s->actor_count) {
        if (q->version>0 && q->op==ACTOR_LOGIC_ANIMATE) {
            r.status=ACTOR_LOGIC_IGNORED; *out=r; return r.status;
        }
        return ACTOR_LOGIC_INVALID;
    }
    a=&s->actors[q->actor_id];
    if (q->op==ACTOR_LOGIC_ANIMATE && q->version==0 && (q->value==0xfd || q->value==0xfe)) {
        int repeat=q->extra<128?(int)q->extra:(int)q->extra-256;
        uint8_t speaking=q->value==0xfe?128:0;
        if (a->anim_repeat!=repeat) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_ANIM_REPEAT,q->actor_id,a->anim_repeat,repeat};
        if (a->speaking!=speaking) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_SPEAKING,q->actor_id,a->speaking,speaking};
        a->anim_repeat=(int8_t)repeat; a->speaking=speaking;
    } else if (q->op==ACTOR_LOGIC_ANIMATE && q->version>0 && q->value>=0xf4 && q->value<=0xfb) {
        /* v1/v2 encoded chore 3 changes direction; chore 4 schedules a turn.
         * Costume-bearing direction changes need the native costume service. */
        if (q->value==246) {
            if (!q->game_profile_known || (q->zak_game && !s->room_context_known) ||
                (q->zak_game && s->current_room==182 && !q->script_number_known)) {
                r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_GAME_PROFILE;*out=r;return r.status;
            }
            if (q->zak_game && s->current_room==182 && q->script_number==82) {
                r.status=ACTOR_LOGIC_UNCHANGED;*out=r;return r.status;
            }
        }
        static const unsigned direction[4]={270,90,180,0};
        unsigned next=direction[(unsigned)q->value&3], chore=65u-((unsigned)q->value>>2);
        if (chore==3) {
            if (a->facing!=next && a->costume) {
                r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_COSTUME;*out=r;return r.status;
            }
            uint8_t moving=a->moving & (uint8_t)~4u;
            if (a->moving!=moving) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_MOVING,q->actor_id,a->moving,moving};
            if (a->facing!=next) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_FACING,q->actor_id,a->facing,(int)next};
            a->moving=moving;a->facing=(uint16_t)next;
        } else if (!a->ignore_turns) {
            uint8_t moving=a->moving|4u;
            if (a->target_facing!=next) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_TARGET_FACING,q->actor_id,a->target_facing,(int)next};
            if (a->moving!=moving) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_MOVING,q->actor_id,a->moving,moving};
            a->target_facing=(uint16_t)next;a->moving=moving;
            r.followup_pending=true;r.needs=ACTOR_NEEDS_TICKS;
        }
    } else if (q->op==ACTOR_LOGIC_ANIMATE && q->version==0 && q->value!=0xff) {
        if (!s->room_context_known) {r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_ROOM_CONTEXT;*out=r;return r.status;}
        if (a->room==s->current_room) {r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_COSTUME;*out=r;return r.status;}
        int repeat=q->extra<128?(int)q->extra:(int)q->extra-256;
        if (a->anim_repeat!=repeat) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_ANIM_REPEAT,q->actor_id,a->anim_repeat,repeat};
        a->anim_repeat=(int8_t)repeat;
        if (q->value>=4 && q->value<=7) {
            static const unsigned direction[4]={270,90,180,0};unsigned next=direction[(unsigned)q->value&3];
            if (a->facing!=next) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_FACING,q->actor_id,a->facing,(int)next};
            a->facing=(uint16_t)next;
        }
    } else if (q->op==ACTOR_LOGIC_WALK || q->op==ACTOR_LOGIC_PLACE) {
        if (!s->room_context_known) {r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_ROOM_CONTEXT;*out=r;return r.status;}
        if (q->value<INT16_MIN || q->value>INT16_MAX || q->extra<INT16_MIN || q->extra>INT16_MAX) {
            r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_COORDINATE_POLICY;*out=r;return r.status;
        }
        if (a->room==s->current_room) {
            if (q->op!=ACTOR_LOGIC_WALK || q->version==0) {
                r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_GEOMETRY|
                    (q->version==0?ACTOR_NEEDS_WALK_QUEUE:ACTOR_NEEDS_VISIBILITY);*out=r;return r.status;
            }
            if (!valid_hash(s->room_sha256)) {
                r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_ROOM_CONTEXT;*out=r;return r.status;
            }
            if (s->geometry_min_x>s->geometry_max_x || s->geometry_min_y>s->geometry_max_y || s->box_count>255 ||
                !q->request_id || q->request_id<=s->last_request_id || q->reset_epoch!=s->reset_epoch)
                return ACTOR_LOGIC_INVALID;
            s->geometry_request=(ActorGeometryRequest){.source=q->source,.version=q->version,.dialect=q->dialect,
                .request_id=q->request_id,.epoch=q->reset_epoch,.actor_generation=a->generation,
                .room_generation=s->room_generation,.actor_id=(uint16_t)q->actor_id,.room=s->current_room,
                .input_x=(int16_t)q->value,.input_y=(int16_t)q->extra,
                .min_x=s->geometry_min_x,.min_y=s->geometry_min_y,.max_x=s->geometry_max_x,
                .max_y=s->geometry_max_y,.box_count=s->box_count,.actor_x=a->x,.actor_y=a->y,
                .actor_moving=a->moving,.actor_walkbox=a->walkbox,.prior_dest_x=a->walk_dest_x,
                .prior_dest_y=a->walk_dest_y,.prior_dest_dir=a->walk_dest_dir,.prior_dest_box=a->walk_dest_box,
                .prior_current_box=a->walk_current_box,.prior_point3_x=a->walk_point3_x};
            memcpy(s->geometry_request.room_sha256,s->room_sha256,65);s->geometry_pending=true;
            s->last_request_id=q->request_id;
            r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_GEOMETRY;*out=r;return r.status;
        }
        if (q->op==ACTOR_LOGIC_PLACE && (q->version!=2 || a->visible || !s->ego_context_known)) {
            r.status=ACTOR_LOGIC_PENDING;r.needs=ACTOR_NEEDS_VISIBILITY|ACTOR_NEEDS_GAME_PROFILE;*out=r;return r.status;
        }
        if (a->x!=q->value) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_X,q->actor_id,a->x,q->value};
        if (a->y!=q->extra) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_Y,q->actor_id,a->y,q->extra};
        a->x=(int16_t)q->value;a->y=(int16_t)q->extra;
        if (q->op==ACTOR_LOGIC_PLACE) {
            if (!a->need_redraw) r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_NEED_REDRAW,q->actor_id,0,1};
            a->need_redraw=true;
            if (s->ego_actor==q->actor_id && !s->ego_positioned) {
                r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_EGO_POSITIONED,q->actor_id,0,1};
                s->ego_positioned=true;
            }
        }
    } else if ((q->op==ACTOR_LOGIC_SOUND || q->op==ACTOR_LOGIC_TALK_COLOR) && q->version>0) {
        if (q->op==ACTOR_LOGIC_SOUND) {
            uint16_t sound=(uint16_t)q->value;
            if (a->sound!=sound) {
                r.delta[r.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_SOUND,q->actor_id,a->sound,sound};
                a->sound=sound;
            }
        } else if (q->actor_id==0) {byte=&s->default_talk_color; field=ACTOR_FIELD_DEFAULT_TALK_COLOR;}
        else {
            if (q->version==2 && !q->game_profile_known) {r.status=ACTOR_LOGIC_PENDING; r.needs=ACTOR_NEEDS_GAME_PROFILE; *out=r; return r.status;}
            byte=&a->talk_color; field=ACTOR_FIELD_TALK_COLOR;
        }
        if (byte) {
            unsigned value=(q->actor_id!=0 && q->version==2 && q->maniac_v2_demo && q->value==1)?15:(uint8_t)q->value;
            if (*byte!=value) {r.delta[r.delta_count++]=(ActorLogicDelta){field,q->actor_id,*byte,(int)value}; *byte=(uint8_t)value;}
        }
    } else {
        r.status=ACTOR_LOGIC_PENDING;
        if (q->op==ACTOR_LOGIC_NAME) r.needs=ACTOR_NEEDS_NAME;
        else if (q->op==ACTOR_LOGIC_PALETTE) r.needs=ACTOR_NEEDS_PALETTE;
        else if (q->op==ACTOR_LOGIC_COSTUME || q->op==ACTOR_LOGIC_ANIMATE) r.needs=ACTOR_NEEDS_COSTUME|ACTOR_NEEDS_TICKS;
        else r.needs=ACTOR_NEEDS_GEOMETRY|ACTOR_NEEDS_TICKS;
        *out=r; return r.status;
    }
    r.status=r.delta_count?ACTOR_LOGIC_CHANGED:ACTOR_LOGIC_UNCHANGED; *out=r; return r.status;
}

ActorLogicStatus actor_logic_resolve_geometry(ActorLogicState *s,const ActorGeometryRequest *reply,
    int32_t x,int32_t y,unsigned box,ActorLogicResult *out)
{
    if (!s || !reply || !out || !s->geometry_pending) return ACTOR_LOGIC_INVALID;
    ActorGeometryRequest p=s->geometry_request;
    if (!valid_hash(reply->source.code_sha256) || (reply->source.kind==3 && !valid_hash(reply->source.catalog_sha256)) ||
        !valid_hash(reply->room_sha256) || !same_source(&reply->source,&p.source) ||
        reply->version!=p.version || reply->dialect!=p.dialect || reply->request_id!=p.request_id ||
        reply->epoch!=p.epoch || reply->actor_id!=p.actor_id || reply->actor_generation!=p.actor_generation ||
        reply->room!=p.room || reply->room_generation!=p.room_generation ||
        reply->input_x!=p.input_x || reply->input_y!=p.input_y || strcmp(reply->room_sha256,p.room_sha256) ||
        reply->min_x!=p.min_x || reply->min_y!=p.min_y || reply->max_x!=p.max_x ||
        reply->max_y!=p.max_y || reply->box_count!=p.box_count ||
        reply->actor_x!=p.actor_x || reply->actor_y!=p.actor_y || reply->actor_moving!=p.actor_moving ||
        reply->actor_walkbox!=p.actor_walkbox || reply->prior_dest_x!=p.prior_dest_x ||
        reply->prior_dest_y!=p.prior_dest_y || reply->prior_dest_dir!=p.prior_dest_dir ||
        reply->prior_dest_box!=p.prior_dest_box || reply->prior_current_box!=p.prior_current_box ||
        reply->prior_point3_x!=p.prior_point3_x ||
        s->reset_epoch!=p.epoch || !s->room_context_known || s->current_room!=p.room ||
        s->room_generation!=p.room_generation || !valid_hash(s->room_sha256) || strcmp(s->room_sha256,p.room_sha256) ||
        !s->actors || p.actor_id>=s->actor_count || !actor_matches_request(&s->actors[p.actor_id],&p) || s->box_count>255 ||
        s->geometry_min_x!=p.min_x || s->geometry_min_y!=p.min_y || s->geometry_max_x!=p.max_x ||
        s->geometry_max_y!=p.max_y || s->box_count!=p.box_count ||
        s->geometry_min_x>s->geometry_max_x || s->geometry_min_y>s->geometry_max_y ||
        (box==255 ? (x!=p.input_x || y!=p.input_y) :
         (x<s->geometry_min_x || x>s->geometry_max_x || y<s->geometry_min_y || y>s->geometry_max_y)) ||
        (box>=s->box_count && box!=255)) return ACTOR_LOGIC_INVALID;
    ActorLogicActor *a=&s->actors[p.actor_id];
    ActorLogicResult r={0};r.source=p.source;r.version=p.version;r.dialect=p.dialect;
    r.op=ACTOR_LOGIC_WALK;r.actor_id=p.actor_id;r.value=p.input_x;r.extra=p.input_y;
    r.request_id=p.request_id;r.reset_epoch=p.epoch;
    if (a->x==x && a->y==y) {
        s->geometry_pending=false;r.status=ACTOR_LOGIC_UNCHANGED;*out=r;return r.status;
    }
#define CHANGE(field, old_value, new_value) do { \
    if ((old_value)!=(new_value)) r.delta[r.delta_count++]=(ActorLogicDelta){field,p.actor_id,old_value,new_value}; \
} while(0)
    uint8_t moving=(uint8_t)((a->moving & (uint8_t)~8u)|3u);
    CHANGE(ACTOR_FIELD_WALK_DEST_X,a->walk_dest_x,x);
    CHANGE(ACTOR_FIELD_WALK_DEST_Y,a->walk_dest_y,y);
    CHANGE(ACTOR_FIELD_WALK_DEST_BOX,a->walk_dest_box,(int)box);
    CHANGE(ACTOR_FIELD_WALK_DEST_DIR,a->walk_dest_dir,-1);
    CHANGE(ACTOR_FIELD_WALK_POINT3_X,a->walk_point3_x,32000);
    CHANGE(ACTOR_FIELD_WALK_CURRENT_BOX,a->walk_current_box,a->walkbox);
    CHANGE(ACTOR_FIELD_MOVING,a->moving,moving);
#undef CHANGE
    a->walk_dest_x=(int16_t)x;a->walk_dest_y=(int16_t)y;a->walk_dest_box=(uint8_t)box;
    a->walk_dest_dir=-1;a->walk_point3_x=32000;a->walk_current_box=a->walkbox;a->moving=moving;
    s->geometry_pending=false;r.status=r.delta_count?ACTOR_LOGIC_CHANGED:ACTOR_LOGIC_UNCHANGED;
    r.followup_pending=true;r.needs=ACTOR_NEEDS_TICKS;*out=r;return r.status;
}

bool actor_logic_reset_pending(ActorLogicState *state,uint64_t epoch)
{
    if (!state || epoch<=state->reset_epoch) return false;
    state->reset_epoch=epoch;state->geometry_pending=false;
    memset(&state->geometry_request,0,sizeof(state->geometry_request));return true;
}
