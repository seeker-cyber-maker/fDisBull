/* Authored portable actor fixtures; no target assets or guest. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "overlay/target/scumm/actor_logic.h"
int main(void) {
    ActorLogicActor actors[3]={{0}}; ActorLogicState state={.actors=actors,.actor_count=3};
    ActorLogicRequest q={0}; ActorLogicResult r={0}, old; q.version=2; q.actor_id=1;
    q.dialect=ACTOR_LOGIC_CLASSIC; memset(q.source.code_sha256,'a',64); q.source.code_sha256[64]=0;
    q.source.source_id=3; q.source.pc=9; q.op=ACTOR_LOGIC_SOUND; q.value=7;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].sound==7 && r.delta_count==1 && r.delta[0].before==0 && r.delta[0].after==7);
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_UNCHANGED && r.delta_count==0);
    q.value=258; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].sound==258);
    q.value=65538; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].sound==2);
    q.value=-1; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].sound==65535);
    q.op=ACTOR_LOGIC_TALK_COLOR; q.actor_id=0; q.value=9;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && state.default_talk_color==9);
    q.actor_id=1; q.value=1;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_GAME_PROFILE);
    assert(actors[1].talk_color==0 && r.source.source_id==3 && r.source.pc==9);
    q.game_profile_known=true; q.maniac_v2_demo=true;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].talk_color==15);
    q.value=257; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].talk_color==1);
    q.version=0; q.op=ACTOR_LOGIC_ANIMATE; q.value=0xfe; q.extra=254;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].speaking==128 && actors[1].anim_repeat==-2 && r.delta_count==2);
    q.value=0xfd; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED && actors[1].speaking==0);
    q.value=7; old=r;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && (r.needs&ACTOR_NEEDS_ROOM_CONTEXT));
    assert(actors[1].anim_repeat==-2 && r.delta_count==0 && r.source.pc==9);
    q.dialect=ACTOR_LOGIC_NES; q.op=ACTOR_LOGIC_WALK;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_DIALECT);
    assert(r.version==0 && r.dialect==ACTOR_LOGIC_NES && r.source.kind==0);
    old=r; q.dialect=ACTOR_LOGIC_CLASSIC; q.actor_id=3;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID && memcmp(&r,&old,sizeof r)==0);
    q.actor_id=1; q.source.code_sha256[0]='X';
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID && memcmp(&r,&old,sizeof r)==0);
    q.source.code_sha256[0]='a'; q.version=2; q.actor_id=258; q.op=ACTOR_LOGIC_ANIMATE;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_IGNORED && r.actor_id==258);
    q.actor_id=-1; assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_IGNORED && r.actor_id==-1);
    q.version=0; old=r;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID && memcmp(&r,&old,sizeof r)==0);
    /* Source says off-room v0-v2 walks update position immediately and do
     * not schedule geometry/ticks; in-room walks require box adjustment. */
    q.actor_id=1; q.version=2; q.op=ACTOR_LOGIC_WALK; q.value=100; q.extra=50;
    state.room_context_known=true;state.current_room=2;actors[1].room=1;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].x==100 && actors[1].y==50 && r.delta_count==2 && !r.followup_pending);
    actors[1].room=2; q.value=101; old=r;actors[1].generation=42;state.reset_epoch=5;state.room_generation=9;
    state.geometry_min_x=0;state.geometry_min_y=0;state.geometry_max_x=200;state.geometry_max_y=100;
    state.box_count=4;q.request_id=1;q.reset_epoch=5;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_ROOM_CONTEXT && !state.geometry_pending);
    memset(state.room_sha256,'c',64);state.room_sha256[64]=0;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && (r.needs&ACTOR_NEEDS_GEOMETRY));
    assert(actors[1].x==100 && actors[1].y==50 && state.geometry_pending && state.geometry_request.request_id==1);
    ActorGeometryRequest reply=state.geometry_request, bad=reply;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && state.geometry_request.request_id==1);
    bad.epoch++;old=r;
    assert(actor_logic_resolve_geometry(&state,&bad,101,50,1,&r)==ACTOR_LOGIC_INVALID);
    assert(state.geometry_pending && memcmp(&old,&r,sizeof r)==0);
    assert(actor_logic_resolve_geometry(&state,&reply,201,50,1,&r)==ACTOR_LOGIC_INVALID && state.geometry_pending);
    assert(actor_logic_resolve_geometry(&state,&reply,101,50,4,&r)==ACTOR_LOGIC_INVALID && state.geometry_pending);
    bad=reply;bad.source.pc++;
    assert(actor_logic_resolve_geometry(&state,&bad,101,50,1,&r)==ACTOR_LOGIC_INVALID && state.geometry_pending);
    actors[1].x=99;
    assert(actor_logic_resolve_geometry(&state,&reply,101,50,1,&r)==ACTOR_LOGIC_INVALID && state.geometry_pending);
    actors[1].x=100;state.geometry_max_x=199;
    assert(actor_logic_resolve_geometry(&state,&reply,101,50,1,&r)==ACTOR_LOGIC_INVALID && state.geometry_pending);
    state.geometry_max_x=200;
    assert(actor_logic_resolve_geometry(&state,&reply,101,50,1,&r)==ACTOR_LOGIC_CHANGED);
    assert(!state.geometry_pending && actors[1].walk_dest_x==101 && actors[1].walk_dest_y==50 &&
           actors[1].walk_dest_box==1 && actors[1].walk_dest_dir==-1 && actors[1].walk_point3_x==32000 &&
           actors[1].moving==3 && r.followup_pending && r.needs==ACTOR_NEEDS_TICKS);
    assert(actor_logic_resolve_geometry(&state,&reply,101,50,1,&r)==ACTOR_LOGIC_INVALID);
    q.request_id=2;assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING);
    reply=state.geometry_request;assert(actor_logic_reset_pending(&state,6));
    assert(!state.geometry_pending && actor_logic_resolve_geometry(&state,&reply,101,50,1,&r)==ACTOR_LOGIC_INVALID);
    assert(!actor_logic_reset_pending(&state,6));
    q.reset_epoch=6;assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID); /* ID 2 cannot be reused */
    q.request_id=3;assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING);
    reply=state.geometry_request;
    assert(actor_logic_resolve_geometry(&state,&reply,100,50,1,&r)==ACTOR_LOGIC_UNCHANGED);
    assert(!state.geometry_pending && !r.followup_pending); /* already at adjusted point */
    /* Invisible off-room v2 placement commits position/redraw/ego scalars;
     * no show/hide/box adjustment is claimed. */
    actors[1].room=1;state.ego_context_known=true;state.ego_actor=1;
    q.op=ACTOR_LOGIC_PLACE;q.value=11;q.extra=12;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].x==11 && actors[1].y==12 && actors[1].need_redraw && state.ego_positioned);
    assert(r.delta_count==4 && r.delta[0].field==ACTOR_FIELD_X && r.delta[3].field==ACTOR_FIELD_EGO_POSITIONED);
    actors[1].visible=true;q.value=99;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && actors[1].x==11);
    /* Pinned util.cpp:50-53 maps old directions 0,1,2,3 to 270,90,180,0. */
    actors[1].visible=false;actors[1].facing=0;actors[1].moving=4;q.op=ACTOR_LOGIC_ANIMATE;q.value=0xf9;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].facing==90 && actors[1].moving==0 && !r.followup_pending);
    actors[1].moving=1;q.value=0xf4;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].target_facing==270 && actors[1].moving==5 && r.followup_pending && r.needs==ACTOR_NEEDS_TICKS);
    actors[1].ignore_turns=true;q.value=0xf5;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_UNCHANGED && !r.followup_pending);
    actors[1].ignore_turns=false;actors[1].costume=2;q.value=0xfa;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_COSTUME && actors[1].facing==90);
    q.value=246;q.game_profile_known=false;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_GAME_PROFILE);
    q.game_profile_known=true;q.zak_game=true;state.current_room=182;q.script_number_known=true;q.script_number=82;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_UNCHANGED && !r.followup_pending);
    /* V0 off-room animation still assigns repeat and may update facing. */
    q.version=0;q.value=5;q.extra=3;actors[1].facing=0;state.current_room=2;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].anim_repeat==3 && actors[1].facing==90);
    q.source.kind=3;q.source.source_id=1u<<28;q.version=2;q.op=ACTOR_LOGIC_SOUND;q.value=42;old=r;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID && memcmp(&r,&old,sizeof r)==0);
    memset(q.source.catalog_sha256,'b',64);q.source.catalog_sha256[64]=0;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_CHANGED);
    assert(r.source.source_id==(1u<<28) && r.source.kind==3 && r.source.catalog_sha256[0]=='b');
    q.version=1;q.op=ACTOR_LOGIC_WALK;q.actor_id=249;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_PENDING && r.needs==ACTOR_NEEDS_GAME_PROFILE);
    q.version=2;old=r;
    assert(actor_logic_apply(&state,&q,&r)==ACTOR_LOGIC_INVALID && memcmp(&old,&r,sizeof r)==0);
    puts("actor logic: ok"); return 0;
}
