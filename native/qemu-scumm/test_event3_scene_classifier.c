/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/event3_scene.h"
#include "overlay/target/scumm/full_runtime.h"
#include "overlay/target/scumm/handler_registry.h"
#include <assert.h>
#include <string.h>
/* Frozen pre-elevation classifier, used only as a regression oracle. */
static bool previous(const ScummInsn *i,bool full){
 unsigned op=i->op;
 return (full&&(scumm_full_resource_handler(0,i->handler_id)||scumm_full_resource_handler(1,i->handler_id)||scumm_full_is_object_write(i->handler_id)||i->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION||scumm_full_is_service_handler(i->handler_id)||scumm_full_is_audio_handler(i->handler_id)||scumm_full_is_camera_handler(i)||scumm_full_is_inventory_handler(i->handler_id)||scumm_full_is_text_handler(i->handler_id)||i->handler_id==SCUMM_HANDLER_O2_DELAY||i->handler_id==SCUMM_HANDLER_O5_DELAYVARIABLE||i->handler_id==SCUMM_HANDLER_O2_ACTOROPS||i->handler_id==SCUMM_HANDLER_O2_WALKACTORTO||i->handler_id==SCUMM_HANDLER_O2_PUTACTOR||i->handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR||i->handler_id==SCUMM_HANDLER_O_ANIMATEACTOR))||scumm_scene_op(op)||op==S_LIGHTS||op==S_START_SCRIPT||op==S_STOP_SCRIPT||op==S_CHAIN_SCRIPT||op==S_LOAD_ROOM||op==S_YIELD||op==S_STOP;
}
int main(void){
 unsigned intended=0;int32_t vars[256]={0};ScummFullState full={.vars=vars,.variable_count=256};uint8_t code[1024]={0};
 for(unsigned v=0;v<3;v++)for(unsigned op=0;op<256;op++){
  ScummInsn i;memset(&i,0,sizeof i);code[0]=op;(void)scumm_full_decode(v,0,code,sizeof code,0,&full,&i);
  bool old=previous(&i,true),now=scumm_event3_scene_op(&i,true,v),setter=i.handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION || i.handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON || i.handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF || i.handler_id==SCUMM_HANDLER_O5_LOADROOM || i.handler_id==SCUMM_HANDLER_O2_VERBOPS || i.handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS;
  assert(scumm_event3_scene_op(&i,false,v)==previous(&i,false));
  assert(now==(old||(v>0&&setter)||(v==0&&i.handler_id==SCUMM_HANDLER_O_SETBITVAR)));
  if(now!=old){assert((v>0&&setter)||(v==0&&i.handler_id==SCUMM_HANDLER_O_SETBITVAR));intended++;}
 }
 assert(intended==32);
 for(unsigned v=1;v<=2;v++)for(unsigned alias=0;alias<4;alias++){
  uint8_t room[]={ (uint8_t)(0x33u+(alias<<6)),1,2,2 };ScummInsn i;
  assert(scumm_full_decode(v,0,room,sizeof room,0,&full,&i));assert(scumm_event3_scene_op(&i,true,v));
  room[3]=3;assert(scumm_full_decode(v,0,room,sizeof room,0,&full,&i));assert(!scumm_event3_scene_op(&i,true,v));
 }
 return 0;
}
