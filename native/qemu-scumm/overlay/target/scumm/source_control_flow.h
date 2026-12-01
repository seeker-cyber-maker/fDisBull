/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SOURCE_CONTROL_FLOW_H
#define FDISBULL_SOURCE_CONTROL_FLOW_H
#include "early.h"
#include "handler_registry.h"
/* Potential graph edges only; this does not change execution or retirement. */
static inline bool scumm_source_room_transition(unsigned version,bool full,const ScummInsn *insn){
 return insn&&(insn->op==S_LOAD_ROOM||(full&&version>0&&insn->handler_id==SCUMM_HANDLER_O5_LOADROOM));
}
#endif
