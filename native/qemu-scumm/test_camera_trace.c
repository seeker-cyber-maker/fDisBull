/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/camera_logic.h"
#include <assert.h>
int main(void){
 ScummCameraState state={.current_x=480,.destination_x=800,.mode=SCUMM_CAMERA_NORMAL,.generation=4};
 ScummCameraEnvironment env={.version=2,.state_context_known=true,.screen_width=320,.min_x_binding=true,.min_x_known=true,.min_x=160,.max_x_binding=true,.max_x_known=true,.max_x=480};
 ScummCameraResult captured,plain;
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_SET_AT,100,true,&captured)==SCUMM_CAMERA_PLAN_READY);
 assert(captured.after.current_x==480 && captured.after.destination_x==800 && captured.after.generation==5 && captured.delta_count==2);
 assert(captured.deltas[0].field==1 && captured.deltas[0].before==480 && captured.deltas[0].after==800);
 assert(captured.deltas[1].field==1 && captured.deltas[1].before==800 && captured.deltas[1].after==480);
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_SET_AT,100,false,&plain)==SCUMM_CAMERA_PLAN_READY);
 assert(plain.delta_count==0 && plain.after.generation==captured.after.generation && plain.after.current_x==captured.after.current_x);
 ScummCameraActor actors[2]={{.known=true,.valid=true,.id=0,.room=1},{.known=true,.valid=true,.id=1,.room=1,.real_x=100}};
 state=(ScummCameraState){.current_x=200,.destination_x=200,.mode=SCUMM_CAMERA_NORMAL,.moving_to_actor=1,.left_trigger=1,.right_trigger=10,.generation=7};
 env.current_room_known=true;env.current_room=1;env.trigger_context_known=true;env.screen_start_strip_known=true;env.actor_table_known=true;env.actor_count=2;env.actors=actors;
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_FOLLOW_ACTOR,1,true,&captured)==SCUMM_CAMERA_PLAN_READY);
 assert(captured.delta_count==6 && captured.after.current_x==480 && captured.after.generation==8);
 assert(captured.deltas[0].field==4 && captured.deltas[1].field==5 && captured.deltas[2].field==1 && captured.deltas[3].field==2 && captured.deltas[4].field==1 && captured.deltas[5].field==6);
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_FOLLOW_ACTOR,1,false,&plain)==SCUMM_CAMERA_PLAN_READY && plain.delta_count==0 && plain.after.generation==8 && plain.after.current_x==480);
 state=(ScummCameraState){.current_x=203,.destination_x=240,.mode=SCUMM_CAMERA_PAN,.screen_start_strip=5,.generation=10};
 env.room_width=640;env.strip_count=40;env.strip_count_known=true;
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_FRAME_TICK,0,true,&captured)==SCUMM_CAMERA_PLAN_READY);
 assert(captured.delta_count==3 && captured.deltas[0].field==1 && captured.deltas[0].before==203 && captured.deltas[0].after==200);
 assert(captured.deltas[1].field==1 && captured.deltas[1].before==200 && captured.deltas[1].after==208);
 assert(captured.deltas[2].field==3 && captured.deltas[2].before==5 && captured.deltas[2].after==6);
 assert(scumm_camera_plan_capture(&state,&env,SCUMM_CAMERA_FRAME_TICK,0,false,&plain)==SCUMM_CAMERA_PLAN_READY && plain.delta_count==0 && plain.after.generation==captured.after.generation && plain.after.current_x==208);
 return 0;
}
