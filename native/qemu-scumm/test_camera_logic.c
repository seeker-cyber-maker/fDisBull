/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/camera_logic.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static ScummCameraEnvironment env0(void) {
    ScummCameraEnvironment e={0};e.version=2;e.dialect=0;e.current_room_known=true;e.current_room=1;
    e.state_context_known=true;e.trigger_context_known=true;e.screen_start_strip_known=true;
    e.screen_width=320;e.room_width=640;e.strip_count_known=true;e.strip_count=40;
    return e;
}
static ScummCameraState state0(void) {
    ScummCameraState s={.current_x=200,.destination_x=300,.screen_start_strip=10,
      .left_trigger=5,.right_trigger=35,.mode=SCUMM_CAMERA_FOLLOW,.follow_actor=7,
      .moving_to_actor=1,.generation=4};return s;
}
static void same(const ScummCameraState *a,const ScummCameraState *b) {
    assert(a->current_x==b->current_x&&a->destination_x==b->destination_x&&
      a->screen_start_strip==b->screen_start_strip&&a->mode==b->mode&&
      a->follow_actor==b->follow_actor&&a->moving_to_actor==b->moving_to_actor&&
      a->generation==b->generation);
}
int main(void) {
    ScummCameraResult r;ScummCameraState s=state0();ScummCameraEnvironment e=env0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_PAN_TO,20,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==200&&r.after.destination_x==160&&r.after.mode==SCUMM_CAMERA_PAN&&
      r.after.follow_actor==7&&!r.after.moving_to_actor&&r.after.generation==5);
    assert(!r.effects.logical_x_moved&&!r.effects.viewport_refresh_calls&&!r.effects.scroll_script_calls);

    s=state0();e.min_x_binding=true;e.min_x_known=true;e.min_x=160;e.max_x_binding=true;e.max_x_known=true;e.max_x=500;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_SET_AT,10,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.mode==SCUMM_CAMERA_NORMAL&&r.after.current_x==160&&r.after.destination_x==80&&
      !r.after.moving_to_actor&&r.effects.logical_x_moved);
    e.min_x_known=false;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_SET_AT,10,&r)==SCUMM_CAMERA_NEEDS_CONTEXT);
    same(&r.after,&s);assert(r.needs&SCUMM_CAMERA_NEED_BOUNDS);
    s=(ScummCameraState){.current_x=160,.destination_x=160,.mode=SCUMM_CAMERA_NORMAL};
    e=env0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_SET_AT,30,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==240&&r.effects.logical_x_moved);
    e=env0();s=state0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_SET_AT,INT32_MAX,&r)==SCUMM_CAMERA_INVALID);
    same(&r.after,&s);
    e=env0();s=state0();e.camera_pos_binding=true;e.camera_pos_variable=4;
    e.variable_count_known=true;e.variable_count=10;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_VAR_SYNC,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.effects.write_camera_pos&&r.effects.camera_pos_variable==4&&r.effects.camera_pos_value==25);
    e.camera_pos_binding=false;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_VAR_SYNC,0,&r)==SCUMM_CAMERA_NEEDS_CONTEXT);
    same(&r.after,&s);
    e=env0();e.camera_min_var_binding=true;e.camera_min_variable=5;
    e.camera_max_var_binding=true;e.camera_max_variable=6;e.variable_count_known=true;e.variable_count=10;
    assert(scumm_camera_plan_scroll_limits(&s,&e,0,100,&r)==SCUMM_CAMERA_PLAN_READY);
    same(&r.after,&s);
    assert(r.effects.write_camera_min_x&&r.effects.camera_min_variable==5&&r.effects.camera_min_value==160&&
      r.effects.write_camera_max_x&&r.effects.camera_max_variable==6&&r.effects.camera_max_value==480);

    ScummCameraActor actors[3]={{.known=true,.valid=false,.id=0},
      {.known=true,.valid=true,.id=1,.room=1,.real_x=20},
      {.known=true,.valid=true,.id=2,.room=9,.real_x=50}};
    e.actor_table_known=true;e.actor_count=3;e.actors=actors;
    s=state0();s.follow_actor=1;s.screen_start_strip=10;s.current_x=160;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FOLLOW_ACTOR,1,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.mode==SCUMM_CAMERA_FOLLOW&&r.after.follow_actor==1&&r.after.current_x==160&&
      r.after.destination_x==300&&!r.after.moving_to_actor&&r.effects.inventory_script_ex_calls==1&&
      r.effects.actors_need_redraw&&!r.effects.logical_x_moved);
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FOLLOW_ACTOR,2,&r)==SCUMM_CAMERA_NEEDS_ROOM_TRANSITION);
    same(&r.after,&s);assert(r.target_room==9);
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FOLLOW_ACTOR,3,&r)==SCUMM_CAMERA_INVALID);
    same(&r.after,&s);

    s=(ScummCameraState){.current_x=160,.destination_x=320,.mode=SCUMM_CAMERA_PAN,.generation=2};
    e=env0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==168&&r.after.destination_x==320&&r.after.mode==SCUMM_CAMERA_PAN&&
      r.effects.viewport_refresh_calls==1&&r.effects.logical_x_moved&&!r.effects.scroll_script_call_due);
    s=r.after;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY&&r.after.current_x==176);
    e.snap_scroll=true;s=r.after;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY&&r.after.current_x==320);

    s=(ScummCameraState){.current_x=160,.destination_x=160,.screen_start_strip=20,
      .left_trigger=5,.right_trigger=35,.mode=SCUMM_CAMERA_FOLLOW,.follow_actor=1};
    e=env0();e.actor_table_known=true;e.actor_count=3;e.actors=actors;
    actors[1].real_x=70;e.scroll_script_binding=true;e.scroll_script_value_known=true;
    e.scroll_script_id=12;e.camera_pos_binding=true;e.camera_pos_variable=4;
    e.variable_count_known=true;e.variable_count=10;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.moving_to_actor&&r.after.destination_x==560&&r.after.current_x==168&&
      r.effects.scroll_script_calls==1&&r.effects.scroll_script_call_due&&r.effects.write_camera_pos&&
      r.effects.camera_pos_variable==4&&r.effects.camera_pos_value==168);
    e.scroll_script_value_known=false;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_NEEDS_CONTEXT);
    same(&r.after,&s);assert(r.needs&SCUMM_CAMERA_NEED_SCROLL_SCRIPT);
    /* The reference has two independent step checks: a destination five
     * pixels away is reached and then stepped back during the same tick. */
    s=(ScummCameraState){.current_x=160,.destination_x=165,.mode=SCUMM_CAMERA_PAN};
    e=env0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==160&&!r.effects.logical_x_moved&&r.effects.viewport_refresh_calls==1);
    s=(ScummCameraState){.current_x=32760,.destination_x=32767,.mode=SCUMM_CAMERA_PAN};
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==160); /* first short step wraps, then cameraMoved clamps */
    /* Bound correction returns before any follow actor/trigger dereference. */
    s=(ScummCameraState){.current_x=160,.destination_x=240,.mode=SCUMM_CAMERA_FOLLOW,.follow_actor=7};
    e=env0();e.trigger_context_known=false;e.screen_start_strip_known=false;
    e.min_x_binding=true;e.min_x_known=true;e.min_x=170;
    e.scroll_script_binding=true;e.scroll_script_value_known=false;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==168&&r.effects.viewport_refresh_calls==1&&r.effects.logical_x_moved&&
      !r.effects.scroll_script_call_due);
    s=(ScummCameraState){.current_x=32760,.destination_x=32760,.mode=SCUMM_CAMERA_PAN};
    e=env0();e.min_x_binding=true;e.min_x_known=true;e.min_x=32767;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==160); /* bound correction short assignment wraps */
    s=(ScummCameraState){.current_x=-32760,.destination_x=-32760,.mode=SCUMM_CAMERA_PAN};
    e=env0();e.max_x_binding=true;e.max_x_known=true;e.max_x=-32767;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==160);
    /* Camera Point coordinates and actor getPos narrow to signed 16 bits. */
    s=(ScummCameraState){.current_x=160,.destination_x=160,.mode=SCUMM_CAMERA_NORMAL};
    e=env0();
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_SET_AT,4096,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==-32768&&r.after.destination_x==-32768);
    s=(ScummCameraState){.current_x=160,.destination_x=160,.screen_start_strip=-4100,
      .left_trigger=0,.right_trigger=40,.mode=SCUMM_CAMERA_FOLLOW,.follow_actor=1};
    e=env0();e.actor_table_known=true;e.actor_count=3;e.actors=actors;actors[1].real_x=4096;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.after.current_x==160);
    /* A pending move-to-actor dereferences the actor without reading follow
     * triggers when the camera mode itself is not FOLLOW. */
    s=(ScummCameraState){.current_x=160,.destination_x=160,.mode=SCUMM_CAMERA_NORMAL,
      .moving_to_actor=1,.follow_actor=1};
    e.trigger_context_known=false;e.screen_start_strip_known=false;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    /* SO_ROOM_SCROLL writes int variables; it keeps int32 multiplication
     * semantics and does not narrow through CameraData's short fields. */
    e=env0();e.camera_min_var_binding=true;e.camera_min_variable=5;
    e.camera_max_var_binding=true;e.camera_max_variable=6;e.variable_count_known=true;e.variable_count=10;
    assert(scumm_camera_plan_scroll_limits(&s,&e,4096,4097,&r)==SCUMM_CAMERA_PLAN_READY);
    assert(r.effects.camera_min_value==480&&r.effects.camera_max_value==480);
    assert(scumm_camera_plan_scroll_limits(&s,&e,INT32_MAX,1,&r)==SCUMM_CAMERA_INVALID);
    s=(ScummCameraState){.current_x=160,.destination_x=160,.mode=SCUMM_CAMERA_PAN};
    e=env0();e.current_room=0;
    assert(scumm_camera_plan(&s,&e,SCUMM_CAMERA_FRAME_TICK,0,&r)==SCUMM_CAMERA_PLAN_READY);
    same(&r.after,&s);assert(r.effects.viewport_refresh_calls==0);
    puts("camera logic assertions passed");return 0;
}
