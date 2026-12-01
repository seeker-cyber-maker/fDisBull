/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "exec/exec-all.h"
#include "system/runstate.h"
#include "overlay/target/scumm/cpu.h"
#include "overlay/target/scumm/text_callsite.h"
#include <assert.h>
#include <setjmp.h>
static jmp_buf stopped;static unsigned began,finished,executed,paused;static bool finished_retired;
Object *object_dynamic_cast_assert(Object *obj,const char *name,const char *file,int line,const char *func){(void)name;(void)file;(void)line;(void)func;return obj;}
int vm_stop(RunState state){(void)state;paused++;return 0;}
G_NORETURN void cpu_loop_exit(CPUState *cpu){(void)cpu;longjmp(stopped,1);}
void scumm_root_boundary(ScummCPU *cpu){(void)cpu;}
void scumm_event3_begin(ScummCPU *cpu,unsigned mask){(void)cpu;(void)mask;began++;}
void scumm_event3_finish(ScummCPU *cpu,bool retired,unsigned status,uint32_t pc){(void)cpu;(void)status;(void)pc;finished++;finished_retired=retired;}
void scumm_event3_full_capture(ScummCPU *cpu,const ScummFullCapture *capture){(void)cpu;(void)capture;}
void scumm_event3_legacy_capture(ScummCPU *cpu,const ScummEvent *capture){(void)cpu;(void)capture;}
void scumm_observe(ScummTrace *trace,const ScummEvent *capture,const uint8_t *code){(void)trace;(void)capture;(void)code;}
bool text_source_from_view(const ScummCodeView *v,uint32_t id,TextLogicSource *out){(void)v;(void)id;memset(out,0,sizeof *out);return true;}
bool scumm_resource_prepare(ScummCPU *cpu){(void)cpu;return true;}
void scumm_resource_commit(ScummCPU *cpu){(void)cpu;}
bool scumm_full_execute(unsigned v,unsigned d,const uint8_t *code,size_t size,ScummState *state,ScummFullState *f,ScummFullCapture *capture){(void)v;(void)d;(void)code;(void)size;(void)f;(void)capture;executed++;state->pc=1;state->retired++;state->status=S_WAIT;return true;}
bool scumm_execute_runtime(unsigned v,const uint8_t *code,size_t size,ScummState *state,unsigned mask,ScummEvent *capture,ScummRuntime *runtime){(void)v;(void)code;(void)size;(void)state;(void)mask;(void)capture;(void)runtime;assert(0);return false;}
bool scumm_full_decode(unsigned v,unsigned d,const uint8_t *code,size_t size,uint32_t pc,const ScummFullState *f,ScummInsn *insn){(void)v;(void)d;(void)code;(void)size;(void)pc;(void)f;(void)insn;return false;}
bool scumm_full_resolve(unsigned v,const ScummFullState *f,const ScummArg *a,int32_t *out){(void)v;(void)f;(void)a;(void)out;return false;}
void object_inventory_headless_stage_clear(ObjectInventoryHeadlessStage *p){(void)p;}
void object_visual_intrinsic_stage_clear(ObjectVisualIntrinsicStage *p){(void)p;}
bool scumm_decode(unsigned v,const uint8_t *code,size_t size,uint32_t pc,ScummInsn *out){(void)v;(void)code;(void)size;(void)pc;(void)out;return false;}
bool scumm_resolve_value(unsigned v,const ScummState *state,const ScummArg *arg,uint16_t *out){(void)v;(void)state;(void)arg;(void)out;return false;}
bool scumm_room_prepare(ScummCPU *cpu,const ScummInsn *insn,uint16_t target){(void)cpu;(void)insn;(void)target;assert(0);return false;}
void scumm_room_commit_objects(ScummCPU *cpu){(void)cpu;assert(0);}
void helper_scumm_step(CPUArchState *,uint32_t);void helper_scumm_observe(CPUArchState *);
int main(void){
 for(unsigned mask=0;mask<=3;mask++){
  ScummCPU *cpu=g_new0(ScummCPU,1);ScummScheduler *sched=g_new0(ScummScheduler,1);cpu->scheduler=sched;sched->slot_capacity=3;
  uint8_t code[]={0};ScummViewResource res={.bytes=code,.size=1,.id=8,.version=2};memset(res.sha256,'a',64);ScummCodeView view={.resource=&res,.body_size=1};memset(view.body_sha256,'a',64);ScummCodeView store[1];cpu->full_registry=(ScummViewRegistry){.views=store,.capacity=1};uint32_t id;assert(scumm_view_intern(&cpu->full_registry,&view,&id));
  sched->slots[1]=(ScummSchedSlot){.status=SCUMM_SLOT_RUNNABLE,.scope=SCUMM_SCOPE_GLOBAL,.script_id=8,.starts=1};sched->slots[2]=(ScummSchedSlot){.status=SCUMM_SLOT_RUNNABLE,.scope=SCUMM_SCOPE_ROOM,.script_id=ROOM_EXEC_ENTRY,.room_id=45,.starts=1};
  cpu->active_slot=1;cpu->scan_index=1;cpu->root_pass_active=true;cpu->full.root_script_id=8;cpu->full.view_id=id;cpu->full.active_slot=1;cpu->full.active_generation=1;cpu->env=(CPUArchState){.version=2,.full_mode=true,.multiglobal=true,.events3=mask!=0,.view_id=id,.code_size=1,.active_script=8,.budget=100};cpu->env.state.status=S_RUNNING;
  began=finished=executed=paused=0;finished_retired=false;
  if(!setjmp(stopped)){helper_scumm_step(&cpu->env,mask);if(mask)helper_scumm_observe(&cpu->env);assert(0);}
  assert(executed==1&&paused==1&&cpu->env.state.status==S_BLOCKED&&cpu->active_slot==1&&cpu->env.view_id==id&&cpu->env.state.pc==1&&cpu->env.state.retired==1);
  assert(mask?(began==1&&finished==1&&finished_retired):(began==0&&finished==0));g_free(sched);g_free(cpu);
 }
 return 0;
}
