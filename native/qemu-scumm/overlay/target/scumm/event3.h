/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_EVENT3_H
#define FDB_SCUMM_EVENT3_H
#include "qapi/error.h"
#include "qemu/typedefs.h"
#include "early.h"
#include "event3_scene.h"
#include "full_runtime.h"

typedef struct ScummEvent3 ScummEvent3;
struct ArchCPU;
ScummEvent3 *scumm_event3_new(uint64_t epoch);
void scumm_event3_free(ScummEvent3 *event3);
void scumm_event3_begin(struct ArchCPU *cpu, unsigned mask);
void scumm_event3_legacy_capture(struct ArchCPU *cpu, const ScummEvent *capture);
void scumm_event3_full_capture(struct ArchCPU *cpu, const ScummFullCapture *capture);
void scumm_event3_finish(struct ArchCPU *cpu, bool retired, unsigned boundary_status, uint32_t next_pc);
void scumm_event3_clock(struct ArchCPU *cpu,uint64_t epoch,uint64_t id,uint32_t delta,unsigned slot,int32_t before,int32_t after,unsigned old_status,unsigned new_status);
void scumm_event3_camera_frame(struct ArchCPU *,uint64_t epoch,uint64_t id,
 const ScummCameraResult *,int32_t position_before,int32_t position_after,
 unsigned old_start,unsigned old_end,unsigned new_start,unsigned new_end,
 uint64_t ui_before,uint64_t ui_after);
bool scumm_event3_can_clear(const struct ArchCPU *cpu);
void scumm_event3_clear(struct ArchCPU *cpu);
size_t scumm_event3_count(const struct ArchCPU *cpu);
char *scumm_event3_json(struct ArchCPU *cpu);
#endif
