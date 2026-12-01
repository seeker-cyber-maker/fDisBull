/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "exec/exec-all.h"
#include "exec/helper-proto.h"
#include "system/runstate.h"
#include "cpu.h"
#include "text_callsite.h"
static bool text_name_digest(const uint8_t *bytes,size_t size,char out[65],void *opaque)
{
 (void)opaque;g_autofree char *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 if(!hash)return false;memcpy(out,hash,65);return true;
}
static G_NORETURN void pause_cpu(CPUArchState *env)
{
 CPUState *cs=env_cpu(env);
 ScummCPU *cpu=SCUMM_CPU(cs);
 if(cpu->event3_boundary_done)cpu->event3_boundary_done=false;else scumm_root_boundary(cpu);
 vm_stop(RUN_STATE_PAUSED);
 cs->exception_index=EXCP_INTERRUPT;cpu_loop_exit(cs);
}
void helper_scumm_fetch_fault(CPUArchState *env)
{env->state.status=S_FAULT;env->state.fault=S_BAD_PC;pause_cpu(env);}
static void finish_step(CPUArchState *env)
{
 if(env->state.status==S_RETURN||env->state.status==S_WAIT||env->state.status==S_BLOCKED){pause_cpu(env);}
 if(env->run_retired>=env->budget){env->state.status=S_BUDGET;pause_cpu(env);}
}
void helper_scumm_step(CPUArchState *env,uint32_t mask)
{
 ScummCPU *cpu=SCUMM_CPU(env_cpu(env));
 if(env->events3 && mask)scumm_event3_begin(cpu,mask);
 if(env->multiglobal && !scumm_multi_prepare(cpu)){
  if(env->events3 && mask)scumm_event3_finish(cpu,false,env->state.status,env->state.pc);
  pause_cpu(env);
 }
 if(env->full_mode){
  const ScummCodeView *view=scumm_view_get(&cpu->full_registry,env->view_id);
  g_strlcpy(cpu->full.active_code_sha256,cpu->sha256,sizeof(cpu->full.active_code_sha256));cpu->full.active_script=env->active_script;
  cpu->full.active_name_source=(ActorNameSource){.view_id=env->view_id,.resource_kind=view->resource->kind,.resource_id=view->resource->id,.body_offset=view->body_offset,.body_size=view->body_size};
  g_strlcpy(cpu->full.active_name_source.resource_sha256,view->resource->sha256,65);
  g_strlcpy(cpu->full.active_name_source.code_sha256,view->body_sha256,65);
  memset(&cpu->full.active_text_source,0,sizeof(cpu->full.active_text_source));
  (void)text_source_from_view(view,env->view_id,&cpu->full.active_text_source);
 }
 if(env->full_mode){
  const ScummCodeView *view=scumm_view_get(&cpu->full_registry,env->view_id);
  cpu->full.live_runtime=&cpu->runtime;cpu->full.live_scheduler=cpu->scheduler;
  cpu->full.live_view_registry=&cpu->full_registry;cpu->full.live_text_digest=text_name_digest;
  ObjectInventoryRootScopeProof *proof=&cpu->full.live_root_scope;
  memset(proof,0,sizeof(*proof));
  if(!cpu->scheduler&&!cpu->root_enabled&&!env->multiglobal&&
     !cpu->full.scheduler_enabled&&!cpu->full.resource_count&&view&&view->source_kind==0&&
     view->resource==&cpu->full_resource&&view->resource->kind==0&&
     env->view_id==cpu->full.view_id&&cpu->full.active_slot==0&&cpu->full.active_generation==0){
   *proof=(ObjectInventoryRootScopeProof){.present=1,.raw_root=1,.no_scheduler=1,.no_root_slots=1,
    .no_multiglobal=1,.scheduling_disabled=1,.zero_script_resources=1,
    .root_resource_kind=view->resource->kind,.root_resource_id=view->resource->id,
    .root_view_id=env->view_id,.active_slot=cpu->full.active_slot,
    .active_generation=cpu->full.active_generation};
   g_strlcpy(proof->root_resource_sha256,view->resource->sha256,sizeof(proof->root_resource_sha256));
   g_strlcpy(proof->active_code_sha256,view->body_sha256,sizeof(proof->active_code_sha256));
  }
  cpu->full.capture_scene=(mask&SCUMM_OBS_SCENE)!=0;
  cpu->full.capture_disasm=(mask&SCUMM_OBS_DISASM)!=0;scumm_resource_prepare(cpu);
 }
 bool ok=env->full_mode?
  scumm_full_execute(env->version,env->dialect,scumm_active_code(cpu),env->code_size,&env->state,&cpu->full,mask?&cpu->full_capture:NULL):
  scumm_execute_runtime(env->version,scumm_active_code(cpu),env->code_size,&env->state,
                        mask,mask?&cpu->observation_pending:NULL,&cpu->runtime);
 if(!ok){
 if(env->full_mode && mask && cpu->full_capture.has_verb_change){free(cpu->full_capture.verb_before);cpu->full_capture.verb_before=NULL;g_assert_not_reached(); /* committed verb operation must retire */}
 if(env->full_mode){cpu->full.live_runtime=NULL;cpu->full.live_scheduler=NULL;cpu->full.live_view_registry=NULL;cpu->full.live_text_digest=NULL;memset(&cpu->full.live_root_scope,0,sizeof(cpu->full.live_root_scope));}
  if(env->full_mode && mask && cpu->full_capture.intrinsic_change){
   object_visual_intrinsic_stage_clear(cpu->full_capture.intrinsic_change);free(cpu->full_capture.intrinsic_change);
   cpu->full_capture.intrinsic_change=NULL;g_assert_not_reached(); /* committed intrinsic must retire */
  }
  if(env->full_mode && env->events3 && mask &&
     (cpu->full_capture.service_phase||cpu->full_capture.has_room_start_change))
   scumm_event3_full_capture(cpu,&cpu->full_capture);
  if(env->events3 && mask)scumm_event3_finish(cpu,false,env->state.status,env->state.pc);
  pause_cpu(env);
 }
 if(env->full_mode)scumm_resource_commit(cpu);
 if(env->events3 && mask){
  if(env->full_mode)scumm_event3_full_capture(cpu,&cpu->full_capture);
  else scumm_event3_legacy_capture(cpu,&cpu->observation_pending);
 }
 if(env->full_mode){cpu->full.live_runtime=NULL;cpu->full.live_scheduler=NULL;cpu->full.live_view_registry=NULL;cpu->full.live_text_digest=NULL;memset(&cpu->full.live_root_scope,0,sizeof(cpu->full.live_root_scope));}
 if(env->full_mode && mask && cpu->full_capture.verb_before){free(cpu->full_capture.verb_before);cpu->full_capture.verb_before=NULL;}
 if(env->full_mode && mask && cpu->full_capture.narrator_change){
  free(cpu->full_capture.narrator_change);cpu->full_capture.narrator_change=NULL;
 }
 if(env->full_mode && mask && cpu->full_capture.intrinsic_change){
  object_visual_intrinsic_stage_clear(cpu->full_capture.intrinsic_change);free(cpu->full_capture.intrinsic_change);cpu->full_capture.intrinsic_change=NULL;
 }
 if(env->full_mode && mask && cpu->full_capture.has_inventory_change){
  object_inventory_headless_stage_clear(&cpu->full_capture.inventory_change);
  cpu->full_capture.has_inventory_change=false;
 }
 ++env->run_retired;
 if (env->multiglobal && mask) cpu->observation_pending.source_script=env->active_script;
 /* Enabled variants commit observations before pausing at yield, return, or
  * budget. Faults and blocked effects exit above and can never be observed. */
 if(!mask){
  if(env->multiglobal)scumm_multi_after_step(cpu);
  finish_step(env);
 }
}
void helper_scumm_observe(CPUArchState *env)
{
 ScummCPU *cpu=SCUMM_CPU(env_cpu(env));
 unsigned boundary=env->state.status;uint32_t next_pc=env->state.pc;
 if(!env->full_mode)scumm_observe(cpu->trace,&cpu->observation_pending,scumm_active_code(cpu));
 if(env->multiglobal)scumm_multi_after_step(cpu);
 else if(env->events3 && cpu->root_enabled && (boundary==S_WAIT||boundary==S_RETURN)){
  scumm_root_boundary(cpu);cpu->event3_boundary_done=true;
 }
 if(env->events3)scumm_event3_finish(cpu,true,boundary,next_pc);
 finish_step(env);
}
