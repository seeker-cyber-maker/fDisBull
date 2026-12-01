/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef SCUMM_CPU_H
#define SCUMM_CPU_H
#include "cpu-qom.h"
#include "exec/cpu-defs.h"
#include "early.h"
#include "resources.h"
#include "scheduler.h"
#include "event3.h"
#include "full_runtime.h"
#include "room_exec_view.h"
#include "source_view.h"
#define CPU_RESOLVING_TYPE TYPE_SCUMM_CPU
#define MMU_USER_IDX 0
enum ScummRoomPhase { ROOM_IDLE, ROOM_PREFLIGHT, ROOM_OBJECTS, ROOM_ENTRY, ROOM_GLOBAL5, ROOM_COMPLETE, ROOM_ACTORS };
enum ScummRoomBlock { ROOM_OK, ROOM_ZERO, ROOM_EXISTING, ROOM_NESTED, ROOM_MISSING, ROOM_MALFORMED, ROOM_OBJECTS_UNSUPPORTED, ROOM_SETUP_UNSUPPORTED, ROOM_GLOBAL5_MISSING, ROOM_CAPACITY, ROOM_EXEC_BLOCKED, ROOM_EXEC_FAULT, ROOM_MAPPER, ROOM_ACTORS_UNSUPPORTED, ROOM_OBJECT_TABLE_INVALID, ROOM_DEPENDENCY_MISSING };
typedef struct CPUArchState {
 ScummState state;
 uint32_t version,code_size,mask;
 uint16_t active_script;
 bool multiglobal,events3,full_mode;
 uint8_t dialect;
 uint32_t view_id,full_fetch_base,full_memory_limit;
 uint64_t budget,run_retired;
} CPUArchState;
typedef struct ScummLiveRoomObject {
 uint16_t id, obim_offset, obcd_offset, obcd_size;
 uint16_t x, y, width, height, walk_x, walk_y;
 uint8_t parent, parent_state, direction;
} ScummLiveRoomObject;
struct ArchCPU {
 CPUState parent_obj;
 CPUArchState env;
 uint8_t code[SCUMM_CODE_MAX+1];
 char sha256[65];
 ScummTrace *trace;
 ScummEvent3 *event3;
 ScummFullState full;
 ScummFullCapture full_capture;
 char full_catalog_sha256[65];
 ScummViewResource full_resource;
 ScummCodeView *full_views;
 ScummViewRegistry full_registry;
 ScummRoomExecutable *full_room_executables;uint32_t full_room_executable_count;
 RoomSlotView full_room_slots[SCUMM_SCHED_MAX_SLOTS];
 ScummRuntime runtime;
 ScummResourceBank *bank;
 ScummScheduler *scheduler;
 bool root_enabled, root_pass_active, objects_enabled, event3_boundary_done;
 uint16_t global_object_count;
 uint8_t global_owner[SCUMM_OBJECT_MAX], global_state[SCUMM_OBJECT_MAX];
 uint32_t root_code_size;
 uint16_t active_slot, scan_index, nested_depth, pending_script, pending_slot;
 char script_hash[SCUMM_RESOURCE_SLOTS * 2][65];
 uint16_t room_entry_offset[SCUMM_RESOURCE_SLOTS];
 struct {
  bool enabled, request_pending, complete, admitted, parsed, setup, published;
  bool entry_called, global5_called, objects_initialized, geometry_initialized;
  bool dependencies_initialized, actors_initialized;
  uint8_t box_count, box_flags[256], sound_count, script_count;
  uint8_t actor_visible[SCUMM_ACTORS], matrix[65280];
  uint32_t matrix_size;
  uint8_t sound_ids[256], script_ids[256];
  uint16_t image_offset;
  char matrix_sha256[65];
  uint16_t live_object_count;
  ScummLiveRoomObject live_objects[256];
  uint8_t phase, blocked;
  uint16_t target;
  uint16_t entry_slot, global_slot, caller_script, object_count, width;
  uint64_t entry_generation, global_generation;
  uint32_t caller_pc, entry_offset, entry_size;
  char target_sha256[65], entry_sha256[65];
  struct { uint16_t id, obim_offset, obcd_offset, obcd_size; } objects[256];
 } room;
 bool start_pending;
 struct { uint16_t slot; uint64_t generation; } nested[SCUMM_SCHED_MAX_CALL_DEPTH];
 uint32_t decode_pc,decode_limit;
 uint32_t source_kind,source_id,source_pc,full_source_view;
 ScummEvent observation_pending;
};
struct ScummCPUClass {
 CPUClass parent_class;
 DeviceRealize parent_realize;
 ResettablePhases parent_phases;
};
void scumm_root_boundary(ScummCPU *cpu);
const uint8_t *scumm_active_code(const ScummCPU *cpu);
const char *scumm_script_hash(ScummCPU *cpu, unsigned id);
uint32_t scumm_full_script_view(const ScummCPU *cpu, uint16_t id);
bool scumm_multi_prepare(ScummCPU *cpu);
void scumm_multi_after_step(ScummCPU *cpu);
bool scumm_multi_pass(ScummCPU *cpu);
void scumm_multi_reset(ScummCPU *cpu);
bool scumm_room_prepare(ScummCPU *cpu, const ScummInsn *insn, uint16_t target);
void scumm_room_reset(ScummCPU *cpu);
void scumm_room_commit_objects(ScummCPU *cpu);
void scumm_object_reset(ScummCPU *cpu);
void scumm_room_after_step(ScummCPU *cpu);
const char *scumm_room_phase(unsigned phase);
const char *scumm_room_block_reason(unsigned reason);
void scumm_tcg_init(void);
void scumm_cpu_translate_code(CPUState *,TranslationBlock *,int *,vaddr,void *);
static inline void cpu_get_tb_cpu_state(CPUArchState *env,vaddr *pc,uint64_t *base,uint32_t *flags)
{*pc=env->full_mode?env->full_fetch_base+env->state.pc:env->state.pc | (env->multiglobal ? ((uint32_t)env->active_script << 16) : 0);*base=0;
 if(env->full_mode)*flags=(env->view_id<<3)|((uint32_t)env->events3<<2)|env->mask;
 else *flags=env->mask|((uint32_t)env->events3<<2);}
#include "exec/cpu-all.h"
bool scumm_resource_prepare(ScummCPU *cpu);
void scumm_resource_commit(ScummCPU *cpu);
#endif
