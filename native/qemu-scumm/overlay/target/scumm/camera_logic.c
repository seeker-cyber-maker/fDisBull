/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "camera_logic.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>

static bool state_valid(const ScummCameraState *s) {
    return s&&s->mode<=SCUMM_CAMERA_PAN&&s->moving_to_actor<=1&&
      s->current_x>=INT16_MIN&&s->current_x<=INT16_MAX&&
      s->destination_x>=INT16_MIN&&s->destination_x<=INT16_MAX;
}
static void fail(ScummCameraResult *r,ScummCameraStatus status,uint32_t needs) {
    r->status=status;r->needs=needs;r->after=r->before;r->logical_mutation=false;r->delta_count=0;memset(&r->effects,0,sizeof r->effects);
}
static uint32_t need_bounds(const ScummCameraEnvironment *e) {
    uint32_t n=0;
    if(e->min_x_binding&&!e->min_x_known)n|=SCUMM_CAMERA_NEED_BOUNDS;
    if(e->max_x_binding&&!e->max_x_known)n|=SCUMM_CAMERA_NEED_BOUNDS;
    return n;
}
static uint32_t need_scroll(const ScummCameraEnvironment *e) {
    if(!e->scroll_script_binding)return 0;
    if(!e->scroll_script_value_known)return SCUMM_CAMERA_NEED_SCROLL_SCRIPT;
    if(e->scroll_script_id<0||e->scroll_script_id>65535)return SCUMM_CAMERA_NEED_SCROLL_SCRIPT;
    if(e->scroll_script_id!=0&&(!e->camera_pos_binding||!e->variable_count_known||
       e->camera_pos_variable<0||(uint32_t)e->camera_pos_variable>=e->variable_count))
        return SCUMM_CAMERA_NEED_CAMERA_POS_VAR;
    return 0;
}
static bool scroll_active(const ScummCameraEnvironment *e) {
    return e->scroll_script_binding&&e->scroll_script_value_known&&e->scroll_script_id!=0;
}
static void add_scroll_effect(const ScummCameraEnvironment *e,int32_t x,ScummCameraEffects *f) {
    if(!scroll_active(e))return;
    f->scroll_script_calls++;
    f->scroll_script_call_due=true;
    f->scroll_script_id=e->scroll_script_id;
    f->write_camera_pos=true;
    f->camera_pos_variable=e->camera_pos_variable;
    f->camera_pos_value=x;
}
static int32_t narrow_i16(int64_t value) {
    uint16_t bits=(uint16_t)(uint64_t)value;
    return bits<=INT16_MAX?(int32_t)bits:(int32_t)bits-65536;
}
static bool multiply8(int32_t value,int32_t *out) {
    int64_t product=(int64_t)value*8;
    if(product<INT32_MIN||product>INT32_MAX)return false;
    *out=(int32_t)product;return true;
}
static void clamp_current_with_vars(ScummCameraState *s,const ScummCameraEnvironment *e) {
    if(e->min_x_binding&&s->current_x<e->min_x)s->current_x=narrow_i16(e->min_x);
    if(e->max_x_binding&&s->current_x>e->max_x)s->current_x=narrow_i16(e->max_x);
}
static void set_camera_at(ScummCameraState *s,const ScummCameraEnvironment *e,int32_t x,
                          ScummCameraEffects *fx) {
    int32_t old_x=s->current_x;
    if(s->mode!=SCUMM_CAMERA_FOLLOW||llabs((long long)x-s->current_x)>e->screen_width/2)
        s->current_x=x;
    s->destination_x=(int16_t)x;
    clamp_current_with_vars(s,e);
    fx->logical_x_moved|=s->current_x!=old_x;
    add_scroll_effect(e,s->current_x,fx);
}
static ScummCameraStatus get_actor(const ScummCameraEnvironment *e,int32_t id,
    const ScummCameraActor **actor,uint32_t *needs) {
    *actor=NULL;
    if(id<0||id>UINT8_MAX)return SCUMM_CAMERA_INVALID;
    if(!e->actor_table_known||(!e->actors&&e->actor_count)){*needs|=SCUMM_CAMERA_NEED_ACTOR;return SCUMM_CAMERA_NEEDS_CONTEXT;}
    if((size_t)id>=e->actor_count)return SCUMM_CAMERA_INVALID;
    for(size_t i=0;i<e->actor_count;i++)if(e->actors[i].id==(uint8_t)id){
        if(!e->actors[i].known){*needs|=SCUMM_CAMERA_NEED_ACTOR;return SCUMM_CAMERA_NEEDS_CONTEXT;}
        if(!e->actors[i].valid)return SCUMM_CAMERA_INVALID;
        *actor=&e->actors[i];return SCUMM_CAMERA_PLAN_READY;
    }
    return SCUMM_CAMERA_INVALID;
}
static bool coord_scaled(int32_t value,int32_t *out) {
    int32_t x;
    if(!multiply8(value,&x))return false;
    *out=narrow_i16(x);return true;
}
static bool camera_state_changed(const ScummCameraState *a,const ScummCameraState *b) {
    return a->current_x!=b->current_x||a->destination_x!=b->destination_x||
      a->screen_start_strip!=b->screen_start_strip||a->mode!=b->mode||
      a->follow_actor!=b->follow_actor||a->moving_to_actor!=b->moving_to_actor;
}
static ScummCameraStatus finish(ScummCameraResult *r) {
    if(r->logical_mutation||camera_state_changed(&r->before,&r->after)){
        if(r->before.generation==UINT64_MAX){fail(r,SCUMM_CAMERA_INVALID,0);return r->status;}
        r->after.generation=r->before.generation+1;
    }
    r->status=SCUMM_CAMERA_PLAN_READY;r->needs=0;return r->status;
}
static uint32_t need_camera_move_inputs(const ScummCameraEnvironment *e) {
    uint32_t n=need_bounds(e);
    if(!e->current_room_known)n|=SCUMM_CAMERA_NEED_ROOM;
    if(e->screen_width<=0||e->room_width<0||e->screen_width>INT16_MAX||e->room_width>INT16_MAX)n|=SCUMM_CAMERA_NEED_ROOM;
    if(!e->strip_count_known||e->strip_count<0)n|=SCUMM_CAMERA_NEED_STRIP_COUNT;
    return n;
}
static void trace_delta(ScummCameraResult *r,bool capture,uint8_t field,int32_t before,int32_t after) {
    if(before==after)return;
    r->logical_mutation=true;
    if(capture)r->deltas[r->delta_count++]=(ScummCameraDelta){field,before,after};
}
#define CAMERA_SET(r,c,s,member,field,value) do { \
    int32_t camera_value=(value); \
    trace_delta((r),(c),(field),(s)->member,camera_value); \
    (s)->member=camera_value; \
} while(0)
static void camera_moved(ScummCameraState *s,const ScummCameraEnvironment *e,ScummCameraEffects *fx,ScummCameraResult *r,bool capture) {
    int32_t half=e->screen_width/2;
    if(s->current_x<half)CAMERA_SET(r,capture,s,current_x,1,half);
    else if(s->current_x>e->room_width-half)CAMERA_SET(r,capture,s,current_x,1,e->room_width-half);
    CAMERA_SET(r,capture,s,screen_start_strip,3,s->current_x/8-e->strip_count/2);
    fx->viewport_refresh_calls++;
}
static ScummCameraStatus camera_tick(ScummCameraState *s,const ScummCameraEnvironment *e,ScummCameraEffects *fx,
                       uint32_t *needs,bool *camera_x_moved,bool *reached_scroll_script,ScummCameraResult *r,bool capture) {
    *needs=need_camera_move_inputs(e);
    *camera_x_moved=false;
    *reached_scroll_script=false;
    if(*needs)return SCUMM_CAMERA_NEEDS_CONTEXT;
    int32_t pos=s->current_x;
    CAMERA_SET(r,capture,s,current_x,1,s->current_x & ~7);
    bool snap=e->snap_scroll||(e->fast_x_binding&&e->fast_x_value!=0);
    if(s->current_x<e->min_x&&e->min_x_binding){
        if(snap)CAMERA_SET(r,capture,s,current_x,1,narrow_i16(e->min_x));else CAMERA_SET(r,capture,s,current_x,1,narrow_i16((int64_t)s->current_x+8));
        camera_moved(s,e,fx,r,capture);*camera_x_moved=pos!=s->current_x;return SCUMM_CAMERA_PLAN_READY;
    }
    if(s->current_x>e->max_x&&e->max_x_binding){
        if(snap)CAMERA_SET(r,capture,s,current_x,1,narrow_i16(e->max_x));else CAMERA_SET(r,capture,s,current_x,1,narrow_i16((int64_t)s->current_x-8));
        camera_moved(s,e,fx,r,capture);*camera_x_moved=pos!=s->current_x;return SCUMM_CAMERA_PLAN_READY;
    }
    const ScummCameraActor *a=NULL;int32_t actor_x=0;
    if(s->mode==SCUMM_CAMERA_FOLLOW){
        if(!e->trigger_context_known||!e->screen_start_strip_known){*needs=SCUMM_CAMERA_NEED_TRIGGERS;return SCUMM_CAMERA_NEEDS_CONTEXT;}
    }
    if(s->mode==SCUMM_CAMERA_FOLLOW||s->moving_to_actor){
        if(!e->actor_table_known||!e->actors){*needs=SCUMM_CAMERA_NEED_ACTOR;return SCUMM_CAMERA_NEEDS_CONTEXT;}
    }
    if(s->mode==SCUMM_CAMERA_FOLLOW){
        ScummCameraStatus as=get_actor(e,s->follow_actor,&a,needs);if(as!=SCUMM_CAMERA_PLAN_READY)return as;
        if(!coord_scaled(a->real_x,&actor_x))return SCUMM_CAMERA_INVALID;
        int32_t t=(actor_x/8)-s->screen_start_strip;
        if(t<s->left_trigger||t>s->right_trigger){
            if(snap){
                if(t>35)CAMERA_SET(r,capture,s,destination_x,2,narrow_i16((int64_t)actor_x+80));
                if(t<5)CAMERA_SET(r,capture,s,destination_x,2,narrow_i16((int64_t)actor_x-80));
            }
            else CAMERA_SET(r,capture,s,moving_to_actor,6,1);
        }
    }
    if(s->moving_to_actor){
        if(!a){ScummCameraStatus as=get_actor(e,s->follow_actor,&a,needs);if(as!=SCUMM_CAMERA_PLAN_READY)return as;}
        if(!coord_scaled(a->real_x,&actor_x))return SCUMM_CAMERA_INVALID;
        CAMERA_SET(r,capture,s,destination_x,2,narrow_i16(actor_x));
    }
    if(e->min_x_binding&&s->destination_x<e->min_x)CAMERA_SET(r,capture,s,destination_x,2,narrow_i16(e->min_x));
    if(e->max_x_binding&&s->destination_x>e->max_x)CAMERA_SET(r,capture,s,destination_x,2,narrow_i16(e->max_x));
    if(snap)CAMERA_SET(r,capture,s,current_x,1,s->destination_x);
    else {
        if(s->current_x<s->destination_x)CAMERA_SET(r,capture,s,current_x,1,narrow_i16((int64_t)s->current_x+8));
        if(s->current_x>s->destination_x)CAMERA_SET(r,capture,s,current_x,1,narrow_i16((int64_t)s->current_x-8));
    }
    if(s->moving_to_actor&&a&&s->current_x/8==actor_x/8)CAMERA_SET(r,capture,s,moving_to_actor,6,0);
    camera_moved(s,e,fx,r,capture);
    *reached_scroll_script=true;
    if(pos!=s->current_x){*camera_x_moved=true;add_scroll_effect(e,s->current_x,fx);}
    return SCUMM_CAMERA_PLAN_READY;
}
ScummCameraStatus scumm_camera_plan_capture(const ScummCameraState *state,const ScummCameraEnvironment *e,
    ScummCameraOp op,int32_t value,bool capture,ScummCameraResult *r) {
    if(!r)return SCUMM_CAMERA_INVALID;
    memset(r,0,sizeof *r);r->target_room=-1;
    if(state)r->before=r->after=*state;
    if(!state_valid(state)||!e||(unsigned)op>SCUMM_CAMERA_FRAME_TICK||
       e->version>2||e->dialect>2||e->actor_count>256||
       (e->actor_count&&!e->actors&&e->actor_table_known)){
        r->status=SCUMM_CAMERA_INVALID;return r->status;}
    r->before=*state;r->after=*state;
    if(!e->state_context_known){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_PROFILE);return r->status;}
    if(op==SCUMM_CAMERA_PAN_TO||op==SCUMM_CAMERA_SET_AT){
        int32_t x;
        if(!coord_scaled(value,&x)){fail(r,SCUMM_CAMERA_INVALID,0);return r->status;}
        if(op==SCUMM_CAMERA_PAN_TO){
        trace_delta(r,capture,2,r->after.destination_x,x);r->after.destination_x=x;
        trace_delta(r,capture,4,r->after.mode,SCUMM_CAMERA_PAN);r->after.mode=SCUMM_CAMERA_PAN;
        trace_delta(r,capture,6,r->after.moving_to_actor,0);r->after.moving_to_actor=0;
            return finish(r);
        }
        uint32_t needs=need_bounds(e)|need_scroll(e);
        if(needs){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,needs);return r->status;}
        trace_delta(r,capture,4,r->after.mode,SCUMM_CAMERA_NORMAL);r->after.mode=SCUMM_CAMERA_NORMAL;
        trace_delta(r,capture,1,r->after.current_x,x);r->after.current_x=x;
        trace_delta(r,capture,2,r->after.destination_x,x);
        int32_t current=x;
        if(e->min_x_binding&&current<e->min_x){int32_t next=narrow_i16(e->min_x);trace_delta(r,capture,1,current,next);current=next;}
        if(e->max_x_binding&&current>e->max_x){int32_t next=narrow_i16(e->max_x);trace_delta(r,capture,1,current,next);}
        set_camera_at(&r->after,e,x,&r->effects);
        trace_delta(r,capture,6,r->after.moving_to_actor,0);r->after.moving_to_actor=0;
        r->effects.logical_x_moved=r->before.current_x!=r->after.current_x;
        return finish(r);
    }
    if(op==SCUMM_CAMERA_FOLLOW_ACTOR){
        if(value<0||value>UINT8_MAX){fail(r,SCUMM_CAMERA_INVALID,0);return r->status;}
        const ScummCameraActor *a=NULL;uint32_t actor_needs=0;
        ScummCameraStatus actor_status=get_actor(e,value,&a,&actor_needs);
        if(actor_status!=SCUMM_CAMERA_PLAN_READY){fail(r,actor_status,actor_needs);return r->status;}
        if(!e->current_room_known){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_ROOM);return r->status;}
        if(a->room!=e->current_room){r->status=SCUMM_CAMERA_NEEDS_ROOM_TRANSITION;r->needs=SCUMM_CAMERA_NEED_ROOM;r->target_room=a->room;return r->status;}
        if(!e->trigger_context_known||!e->screen_start_strip_known){
            fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_TRIGGERS);return r->status;}
        int32_t actor_x;
        if(!coord_scaled(a->real_x,&actor_x)){fail(r,SCUMM_CAMERA_INVALID,0);return r->status;}
        uint8_t old=r->after.follow_actor;
        trace_delta(r,capture,4,r->after.mode,SCUMM_CAMERA_FOLLOW);r->after.mode=SCUMM_CAMERA_FOLLOW;
        trace_delta(r,capture,5,r->after.follow_actor,value);r->after.follow_actor=(uint8_t)value;
        int32_t t=actor_x/8-r->after.screen_start_strip;
        bool reposition=t<r->after.left_trigger||t>r->after.right_trigger;
        if(reposition&&e->screen_width<=0){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_ROOM);return r->status;}
        uint32_t needs=reposition?(need_bounds(e)|need_scroll(e)):0;
        if(needs){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,needs);return r->status;}
        if(reposition){
            int32_t current=r->after.current_x;
            if(llabs((long long)actor_x-current)>e->screen_width/2){
                trace_delta(r,capture,1,current,actor_x);current=actor_x;
            }
            trace_delta(r,capture,2,r->after.destination_x,actor_x);
            if(e->min_x_binding&&current<e->min_x){int32_t next=narrow_i16(e->min_x);trace_delta(r,capture,1,current,next);current=next;}
            if(e->max_x_binding&&current>e->max_x){int32_t next=narrow_i16(e->max_x);trace_delta(r,capture,1,current,next);}
            set_camera_at(&r->after,e,actor_x,&r->effects);
        }
        trace_delta(r,capture,6,r->after.moving_to_actor,0);r->after.moving_to_actor=0;
        r->effects.inventory_script_ex_calls=1u+(old!=(uint8_t)value);
        r->effects.actors_need_redraw=true;
        return finish(r);
    }
    if(op==SCUMM_CAMERA_FRAME_VAR_SYNC){
        if(!e->camera_pos_binding||!e->variable_count_known||e->camera_pos_variable<0||
           (uint32_t)e->camera_pos_variable>=e->variable_count){
            fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_CAMERA_POS_VAR);return r->status;}
        int32_t x=state->current_x;
        r->effects.write_camera_pos=true;r->effects.camera_pos_variable=e->camera_pos_variable;
        r->effects.camera_pos_value=x>=0?x/8:-(int32_t)(((uint32_t)(-(int64_t)x)+7u)/8u);
        return finish(r);
    }
    if(op==SCUMM_CAMERA_FRAME_TICK){
        if(!e->current_room_known){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_ROOM);return r->status;}
        if(e->current_room==0)return finish(r);
        uint32_t needs=need_camera_move_inputs(e);
        if(needs){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,needs);return r->status;}
        if(e->fast_x_binding&&!e->fast_x_known&&!e->snap_scroll){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_FAST_FLAG);return r->status;}
        ScummCameraEnvironment simulated=*e;
        bool scroll_maybe_needed=e->scroll_script_binding&&
            (!e->scroll_script_value_known||(e->scroll_script_id!=0&&!e->camera_pos_binding));
        if(scroll_maybe_needed)simulated.scroll_script_binding=false;
        bool camera_x_moved=false,reached_scroll_script=false;
        ScummCameraStatus tick_status=camera_tick(&r->after,&simulated,&r->effects,&needs,&camera_x_moved,&reached_scroll_script,r,capture);
        if(tick_status!=SCUMM_CAMERA_PLAN_READY){fail(r,tick_status,needs);return r->status;}
        r->effects.logical_x_moved=camera_x_moved;
        r->effects.logical_x_moved=r->before.current_x!=r->after.current_x;
        r->effects.scroll_script_call_due=r->effects.scroll_script_calls!=0;
        if(scroll_maybe_needed&&camera_x_moved&&reached_scroll_script){
            fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,need_scroll(e));return r->status;
        }
        return finish(r);
    }
    fail(r,SCUMM_CAMERA_INVALID,0);return r->status;
}
ScummCameraStatus scumm_camera_plan(const ScummCameraState *state,const ScummCameraEnvironment *environment,ScummCameraOp operation,int32_t value,ScummCameraResult *result)
{return scumm_camera_plan_capture(state,environment,operation,value,false,result);}
ScummCameraStatus scumm_camera_plan_scroll_limits(const ScummCameraState *state,
    const ScummCameraEnvironment *e,int32_t resolved_min,int32_t resolved_max,
    ScummCameraResult *r) {
    if(!r)return SCUMM_CAMERA_INVALID;
    memset(r,0,sizeof *r);r->target_room=-1;
    if(state)r->before=r->after=*state;
    if(!state_valid(state)||!e||e->version>2||e->dialect>2){
        r->status=SCUMM_CAMERA_INVALID;return r->status;
    }
    r->before=*state;r->after=*state;
    if(!e->state_context_known){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_PROFILE);return r->status;}
    if(e->screen_width<=0||e->room_width<0){fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_ROOM);return r->status;}
    if(!e->camera_min_var_binding||!e->camera_max_var_binding||!e->variable_count_known||
       e->camera_min_variable<0||e->camera_max_variable<0||
       (uint32_t)e->camera_min_variable>=e->variable_count||
       (uint32_t)e->camera_max_variable>=e->variable_count){
        fail(r,SCUMM_CAMERA_NEEDS_CONTEXT,SCUMM_CAMERA_NEED_BOUNDS);return r->status;
    }
    int32_t lo,hi;
    if(!multiply8(resolved_min,&lo)||!multiply8(resolved_max,&hi)){
        fail(r,SCUMM_CAMERA_INVALID,0);return r->status;
    }
    int32_t half=e->screen_width/2,right=e->room_width-half;
    if(lo<half)lo=half;
    if(hi<half)hi=half;
    if(lo>right)lo=right;
    if(hi>right)hi=right;
    r->effects.write_camera_min_x=true;r->effects.camera_min_variable=e->camera_min_variable;
    r->effects.camera_min_value=lo;
    r->effects.write_camera_max_x=true;r->effects.camera_max_variable=e->camera_max_variable;
    r->effects.camera_max_value=hi;
    return finish(r);
}
