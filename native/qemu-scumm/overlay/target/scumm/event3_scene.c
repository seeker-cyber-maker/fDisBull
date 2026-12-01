/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "event3_scene.h"
#include "full_runtime.h"
#include "handler_registry.h"
bool scumm_event3_scene_op(const ScummInsn *insn,bool full_mode,unsigned version)
{
 unsigned op=insn->op;
 return (full_mode&&(scumm_full_resource_handler(0,insn->handler_id)||scumm_full_resource_handler(1,insn->handler_id)||scumm_full_is_object_write(insn->handler_id)||insn->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION||scumm_full_is_service_handler(insn->handler_id)||scumm_full_is_audio_handler(insn->handler_id)||scumm_full_is_camera_handler(insn)||scumm_full_is_inventory_handler(insn->handler_id)||scumm_full_is_text_handler(insn->handler_id)||insn->handler_id==SCUMM_HANDLER_O2_DELAY||insn->handler_id==SCUMM_HANDLER_O5_DELAYVARIABLE||(version>0&&insn->handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS)||(version==0&&insn->handler_id==SCUMM_HANDLER_O_SETBITVAR)||(version>0&&insn->handler_id==SCUMM_HANDLER_O2_VERBOPS)||(version>0&&insn->handler_id==SCUMM_HANDLER_O5_LOADROOM)||(version>0&&insn->handler_id==SCUMM_HANDLER_O2_ROOMOPS&&insn->subop==2)||(version>0&&(insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON||insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF))||insn->handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION||insn->handler_id==SCUMM_HANDLER_O2_ACTOROPS||insn->handler_id==SCUMM_HANDLER_O2_WALKACTORTO||insn->handler_id==SCUMM_HANDLER_O2_PUTACTOR||insn->handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR||insn->handler_id==SCUMM_HANDLER_O_ANIMATEACTOR))||scumm_scene_op(op)||op==S_LIGHTS||op==S_START_SCRIPT||op==S_STOP_SCRIPT||
        op==S_CHAIN_SCRIPT||op==S_LOAD_ROOM||op==S_YIELD||op==S_STOP;
}
