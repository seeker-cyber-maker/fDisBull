/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Lifecycle scaffold adapted from fDisBull native/qemu-agi. */
#include "qemu/osdep.h"
#include "source_control_flow.h"
#include "full_resource_catalog.h"
#include "actor_costume_catalog.h"
#include "actor_presentation_catalog.h"
#include "actor_show_scale_catalog.h"
#include "actor_v0_catalog.h"
#include "object_context.h"
#include "object_context_json.h"
#include "audio_catalog.h"
#include "dialog_catalog.h"
#include "verb_catalog.h"
#include "dialog_reset_guard.h"
#include "camera_catalog.h"
#include "ui_catalog.h"
#include "text_catalog.h"
#include "qapi/error.h"
#include "qapi/visitor.h"
#include "qobject/qdict.h"
#include "qobject/qjson.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "qemu/error-report.h"
#include "exec/exec-all.h"
#include "exec/cputlb.h"
#include "exec/helper-proto.h"
#include "gdbstub/helpers.h"
#include "hw/core/sysemu-cpu-ops.h"
#include "accel/tcg/cpu-ops.h"
#include "system/runstate.h"
#include "system/tcg.h"
#include "cpu.h"
#include "full_handler_descriptor.h"
#include "handler_registry.h"
#include "full_time_logic.h"
#include "actor_snapshot_v2.h"
static const char *const resource_types[] = {"costume", "room", "script", "sound"};
static const char *const event_kinds[] = {
 "retire", "actor", "default_talk_color", "resource", "control", "verb"
};
static bool stopped(Object *obj,Error **errp)
{
 if(!tcg_enabled()||runstate_is_running()||qemu_get_cpu(0)!=CPU(obj)||qemu_get_cpu(1)){
  error_setg(errp,"SCUMM_CONTROL: one stopped TCG CPU required");return false;}
 return true;
}
static bool control_available(const ScummCPU *c,Error **errp)
{
 if(c->trace->control_generation==UINT64_MAX||c->trace->epoch==UINT64_MAX||!scumm_event3_can_clear(c)){
  error_setg(errp,"SCUMM_CONTROL: generation exhausted");return false;}
 return true;
}
static void get_uint(Object *obj,Visitor *v,const char *name,void *opaque,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);unsigned f=(uintptr_t)opaque;uint64_t n;
 if(!stopped(obj,errp))return;
 n=f==0?c->env.mask:f==1?c->trace->capacity:f==2?c->env.budget:
   f==3?c->decode_pc:c->decode_limit;
 visit_type_uint64(v,name,&n,errp);
}
static void set_uint(Object *obj,Visitor *v,const char *name,void *opaque,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);unsigned f=(uintptr_t)opaque;uint64_t n;
 if(!visit_type_uint64(v,name,&n,errp)||!stopped(obj,errp))return;
 if((f==0&&n>SCUMM_OBS_MASK)||(f==1&&(n>SCUMM_EVENT_MAX||n<c->trace->count||n<scumm_event3_count(c)))||
    (f==2&&(!n||n>1000000000))||(f==3&&n>c->env.code_size)||
    (f==4&&(!n||n>64))){
  error_setg(errp,"SCUMM_CONTROL: invalid %s",name);return;}
 if(f<3&&!control_available(c,errp))return;
 if(f==0)c->trace->mask=c->env.mask=n;else if(f==1)c->trace->capacity=n;
 else if(f==2)c->env.budget=n;else if(f==3)c->decode_pc=n;else c->decode_limit=n;
 if(f<3)c->trace->control_generation++;
 /* Decode selectors are host queries. The observation mask is a TB key. */
}
/* Preflight every independently owned dialog/speech reset before any guest
 * state changes. An active or unknown speech backend cannot be reset here. */
static bool dialog_reset_available(const ScummCPU *c)
{
 const ScummFullState *f=&c->full;
 if(!f->dialog_context)return !f->audio_talk_enabled;
 if(!f->audio_talk_enabled||!f->resource_context_enabled||!f->audio_context||
    f->audio_adapter.audio!=&f->audio_context->current)return false;
 return dialog_reset_guard(f->dialog_context,&f->audio_talk,&f->initial_audio_talk,
                           &f->audio_adapter,&f->audio_native,&f->resource_runtime,f->resource_epoch);
}
static bool verb_reset_digest(const uint8_t *bytes,size_t size,const char expected[65],void *opaque)
{
 (void)opaque;g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 return actual && !strcmp(actual,expected);
}
static bool verb_reset_prepare(ScummCPU *c,VerbAuthorityResetPlan *plan)
{
 VerbAuthority *a=c->full.verb_authority;VerbComplement *v=c->full.verb_complement;
 if(!a)return !v && !c->full.verb_provenance;
 if(!v || a->runtime!=&c->runtime || a->provenance!=c->full.verb_provenance ||
    a->views!=&c->full_registry || a->version!=c->env.version ||
    a->epoch==UINT64_MAX || v->epoch==UINT64_MAX || v->generation==UINT64_MAX ||
    v->runtime!=&c->runtime || v->provenance!=c->full.verb_provenance || v->views!=&c->full_registry)return false;
 return verb_authority_reset_prepare(a,a->epoch+1,verb_reset_digest,NULL,plan) && verb_authority_reset_ready(plan);
}
static bool bits_reset_prepare(ScummCPU *c,V0BitsReset *plan)
{
 V0BitsContext *bits=c->full.v0_bits_context;if(!bits)return true;
 return bits->epoch!=UINT64_MAX && v0_bits_reset_plan(bits,bits->epoch+1,plan)==V0_BITS_OK && v0_bits_reset_ready(bits,plan);
}
static void restart(ScummCPU *c,const VerbAuthorityResetPlan *verb_plan,const V0BitsReset *bits_plan)
{
 memset(&c->env.state,0,sizeof(c->env.state));c->env.run_retired=0;memset(c->full_room_slots,0,sizeof(c->full_room_slots));
 if(c->env.full_mode){
  ++c->full.service_epoch;++c->full.clock_epoch;g_assert(room_continuation_reset(&c->full.room_continuation,c->full.service_epoch));memset(&c->full.pending,0,sizeof(c->full.pending));
  c->full.box_flags_blocked_reason=0;c->full.v0_bits_blocked_reason=0;c->full.verb_blocked_reason=0;c->full.actor_blocked_reason=0;c->full.actor_pending_needs=0;c->full.object_blocked_reason=0;c->full.object_pending_needs=0;c->full.object_required_hooks=0;c->full.audio_blocked_reason=0;c->full.text_blocked_reason=0;c->full.position_blocked_reason=0;c->full.position_pending_needs=0;c->full.owner_query_blocked_reason=0;c->full.intrinsic_blocked_reason=0;c->full.intrinsic_pending_needs=0;c->full.room_color_blocked_reason=0;c->full.room_load_blocked_reason=0;c->full.room_load_target_known=false;c->full.room_load_target=0;c->full.room_stop_preflight=0;c->full.room_exec_blocked=0;c->full.audio_status=0;c->full.audio_gate=0;c->full.camera_blocked_reason=0;c->full.camera_pending_needs=0;c->full.camera_target_room=-1;c->full.resource_status=FULL_RESOURCE_OK;c->full.costume_status=0;
  if(c->full.v0_bits_context){g_assert(bits_plan && v0_bits_reset_ready(c->full.v0_bits_context,bits_plan));v0_bits_reset_apply(c->full.v0_bits_context,bits_plan);}
  if(c->full.actor_enabled)g_assert(full_actor_reset(&c->full.actor,c->full.service_epoch));
  if(c->full.elevation_context)g_assert(actor_elevation_reset(c->full.elevation_context,c->full.elevation_context->epoch+1));
  if(c->full.room_owned_context)g_assert(room_owned_reset(c->full.room_owned_context,c->full.room_owned_context->epoch+1));
  if(c->full.geometry_context){
   ActorGeometryContext *geometry=c->full.geometry_context;
   memcpy(geometry->flags,geometry->initial_flags,geometry->box_count);
   c->full.actor.state.room_generation=geometry->room_generation;c->full.actor.state.box_count=geometry->box_count;
   g_strlcpy(c->full.actor.state.room_sha256,geometry->resource_sha256,65);
  }
  if(c->full.camera_context)g_assert(scumm_camera_context_reset(c->full.camera_context,c->full.service_epoch));
  if(c->full.text_context)g_assert(text_context_reset(c->full.text_context,c->full.service_epoch));
  if(c->full.dialog_context)g_assert(dialog_reset(c->full.dialog_context,c->full.dialog_context->epoch,c->full.dialog_context->epoch+1)==DIALOG_OK);
  if(c->full.ui_context){
   ObjectInventoryHeadlessUI *u=&c->full.ui_context->ui;
   g_assert(object_inventory_headless_ui_reset(u,u->epoch,c->full.service_epoch)==OIHH_READY);
   u->screen_start_strip=c->full.camera_context->current.screen_start_strip;
   u->screen_end_strip=u->screen_start_strip+c->full.camera_context->profile.strip_count-1;
   g_assert(scumm_ui_viewport_matches(c->full.ui_context,c->full.camera_context));
  }
  if(c->full.v0_context)memcpy(c->full.v0_context->current,c->full.v0_context->initial,c->full.v0_context->count*sizeof(*c->full.v0_context->current));
  if(c->full.show_scale_context)memcpy(c->full.show_scale_context->current,c->full.show_scale_context->initial,c->full.show_scale_context->count*sizeof(*c->full.show_scale_context->current));
  if(c->full.presentation_context)memcpy(c->full.presentation_context->current,c->full.presentation_context->initial,c->full.presentation_context->count*sizeof(*c->full.presentation_context->current));
  if(c->full.costume_context)memcpy(c->full.costume_context->current,c->full.costume_context->initial,c->full.costume_context->count*sizeof(*c->full.costume_context->current));
  if(c->full.actor_names)memset(c->full.actor_names,0,c->full.actor.state.actor_count*sizeof(*c->full.actor_names));
  if(c->full.actor_palette_count)memcpy(c->full.actor_palette,c->full.initial_actor_palette,c->full.actor_palette_count*sizeof(*c->full.actor_palette));
  if(c->full.resource_context_enabled){
   size_t count=c->full.resource_runtime.catalog.entry_count, changed=0;
   g_autofree FullResourceResetDelta *deltas=g_new0(FullResourceResetDelta,MAX(1,2*count));
   g_assert(full_resource_runtime_reset(&c->full.resource_runtime,++c->full.resource_epoch,deltas,2*count,&changed)==FULL_RESOURCE_OK);
   if(c->full.audio_context)g_assert(audio_headless_reset(&c->full.audio_adapter,&c->full.audio_native,c->full.resource_epoch)==AUDIO_HEADLESS_READY);
   if(c->full.audio_talk_enabled)g_assert(audio_talk_idle_reset(&c->full.audio_talk,&c->full.initial_audio_talk,c->full.resource_epoch)==AUDIO_TALK_READY);
  }
  for(uint32_t n=0;n<c->full.resource_count;n++){
   int32_t alias=c->full.resources[n].resource_alias_index;
   c->full.resources[n].resident=c->full.resource_context_enabled && alias>=0?c->full.resource_entries[alias].resident:false;
  }
  memset(c->full.vars,0,c->full.variable_count*sizeof(*c->full.vars));
  if(c->full.actor_enabled && c->full.actor_ego_var>=0)c->full.vars[c->full.actor_ego_var]=c->full.actor.state.ego_actor;
  if(c->full.object_context){
   ObjectContextRuntime *object=c->full.object_context;
   g_assert(object_context_reset(object,object->epoch,object->epoch+1,c->full.object_tables.owner,c->full.object_tables.state,c->full.initial_owner,c->full.initial_state,c->full.object_tables.count)==OBJECT_CONTEXT_OK);
  }
  if(c->full.object_tables.count){
   memcpy(c->full.object_tables.owner,c->full.initial_owner,c->full.object_tables.count);
   memcpy(c->full.object_tables.state,c->full.initial_state,c->full.object_tables.count);
  }
 }
 scumm_runtime_reset(&c->runtime);
 if(c->full.verb_authority){
  g_assert(verb_plan && verb_authority_reset_ready(verb_plan));
  verb_authority_reset_apply(verb_plan);
  g_assert(verb_complement_reset(c->full.verb_complement,c->full.verb_complement->epoch+1));
 }
 if(c->objects_enabled)scumm_object_reset(c);
 if(c->env.multiglobal)scumm_multi_reset(c);
 else if(c->root_enabled){scumm_sched_root_init(c->scheduler,c->runtime.script_id);c->root_pass_active=false;}
 memset(&c->observation_pending,0,sizeof(c->observation_pending));
 scumm_trace_clear(c->trace);
 scumm_event3_clear(c);
 c->trace->control_generation++;
}
static void set_restart(Object *obj,bool value,Error **errp)
{
 if(!stopped(obj,errp))return;
 if(!value){error_setg(errp,"restart requires true");return;}
 if(!control_available(SCUMM_CPU(obj),errp))return;
 if(SCUMM_CPU(obj)->env.full_mode&&!dialog_reset_available(SCUMM_CPU(obj))){error_setg(errp,"SCUMM_FULL: dialog or speech reset unavailable");return;}
 if(SCUMM_CPU(obj)->env.full_mode && (SCUMM_CPU(obj)->full.service_epoch==UINT64_MAX || SCUMM_CPU(obj)->full.clock_epoch==UINT64_MAX || (SCUMM_CPU(obj)->full.room_owned_context && (SCUMM_CPU(obj)->full.room_owned_context->generation==UINT64_MAX || SCUMM_CPU(obj)->full.room_owned_context->epoch==UINT64_MAX)) || (SCUMM_CPU(obj)->full.elevation_context && (SCUMM_CPU(obj)->full.elevation_context->generation==UINT64_MAX || SCUMM_CPU(obj)->full.elevation_context->epoch==UINT64_MAX)) || (SCUMM_CPU(obj)->full.camera_context && SCUMM_CPU(obj)->full.camera_context->current.generation==UINT64_MAX) || (SCUMM_CPU(obj)->full.ui_context && SCUMM_CPU(obj)->full.ui_context->ui.generation==UINT64_MAX) || (SCUMM_CPU(obj)->full.text_context && SCUMM_CPU(obj)->full.text_context->current.generation==UINT64_MAX) || (SCUMM_CPU(obj)->full.audio_context && SCUMM_CPU(obj)->full.audio_context->current.generation==UINT64_MAX) || (SCUMM_CPU(obj)->full.object_context && SCUMM_CPU(obj)->full.object_context->epoch==UINT64_MAX) || (SCUMM_CPU(obj)->full.resource_context_enabled && SCUMM_CPU(obj)->full.resource_epoch==UINT64_MAX))){error_setg(errp,"SCUMM_FULL: service epoch exhausted");return;}
 VerbAuthorityResetPlan verb_plan;V0BitsReset bits_plan;
 if(!bits_reset_prepare(SCUMM_CPU(obj),&bits_plan)){error_setg(errp,"SCUMM_FULL: bitvars reset unavailable");return;}
 if(!verb_reset_prepare(SCUMM_CPU(obj),&verb_plan)){error_setg(errp,"SCUMM_FULL: verb reset unavailable");return;}
 restart(SCUMM_CPU(obj),&verb_plan,&bits_plan);CPU(obj)->exception_index=-1;CPU(obj)->halted=0;
}
void scumm_root_boundary(ScummCPU *c) {
  if (!c->root_enabled)
    return;
  if (c->env.multiglobal) {
    ScummSchedSlot *slot = &c->scheduler->slots[c->active_slot];
    slot->pc = c->env.state.pc;
    slot->retired = c->env.state.retired;
    if (c->env.state.status == S_FAULT || c->env.state.status == S_BLOCKED) {
      /* A failed instruction does not stop or replace its script slot.
       * The CPU terminal latch prevents any subsequent pass until reset. */
      if (c->room.phase == ROOM_ENTRY || c->room.phase == ROOM_GLOBAL5)
        c->room.blocked = c->env.state.status == S_FAULT ? ROOM_EXEC_FAULT : ROOM_EXEC_BLOCKED;
      c->root_pass_active = false;
    }
    return;
  }
  ScummState *state = &c->env.state;
  enum ScummSchedResult result = SCUMM_RUN_CONTINUE;
  if (state->status == S_WAIT)
    result = SCUMM_RUN_YIELD;
  else if (state->status == S_RETURN)
    result = SCUMM_RUN_RETURN;
  else if (state->status == S_FAULT || state->status == S_BLOCKED)
    result = SCUMM_RUN_FAULT;
  scumm_sched_root_boundary(c->scheduler, state->pc, state->retired, result);
  if (state->status != S_BUDGET && state->status != S_READY)
    c->root_pass_active = false;
}
static void set_root_pass(Object *obj, bool value, Error **errp) {
  ScummCPU *c = SCUMM_CPU(obj);
  if (!stopped(obj, errp))
    return;
  if (c->env.full_mode && c->full.scheduler_enabled) {
    error_setg(errp, "SCUMM_FULL: use scumm-full-pass");
    return;
  }
  if (c->env.multiglobal) {
    if (!value || !scumm_multi_pass(c))
      error_setg(errp, "SCUMM_CONTROL: global pass unavailable");
    return;
  }
  if (!value || !c->root_enabled || c->root_pass_active ||
      (c->env.state.status != S_READY && c->env.state.status != S_WAIT) ||
      !scumm_sched_root_pass(c->scheduler)) {
    error_setg(errp, "SCUMM_CONTROL: root pass unavailable");
    return;
  }
  c->root_pass_active = true;
}
static void set_full_pass(Object *obj, bool value, Error **errp)
{
  ScummCPU *cpu = SCUMM_CPU(obj);
  if (!stopped(obj, errp)) return;
  if (!cpu->env.full_mode || !cpu->full.scheduler_enabled || !value || !scumm_multi_pass(cpu))
    error_setg(errp, "SCUMM_FULL: global pass unavailable");
}

static void set_full_camera_frame(Object *obj,const char *text,Error **errp)
{
 if(!stopped(obj,errp))return;
 ScummCPU *cpu=SCUMM_CPU(obj);ScummFullState *full=&cpu->full;
 if(!cpu->env.full_mode || !full->camera_context || !full->ui_context ||
    cpu->env.state.status==S_FAULT || cpu->env.state.status==S_BLOCKED || !text || strlen(text)>1024){
  error_setg(errp,"SCUMM_FULL: camera frame context unavailable");return;
 }
 Error *local=NULL;QObject *object=qobject_from_json(text,&local);
 if(!object){error_propagate(errp,local);return;}
 QDict *dict=qobject_to(QDict,object);uint64_t epoch,id;
 QNum *en=dict?qobject_to(QNum,qdict_get(dict,"epoch")):NULL;
 QNum *in=dict?qobject_to(QNum,qdict_get(dict,"id")):NULL;
 ScummCameraContext *context=full->camera_context;ScummUIContext *ui=full->ui_context;
 if(!dict || qdict_size(dict)!=2 || !en || !in || !qnum_get_try_uint(en,&epoch) || !qnum_get_try_uint(in,&id) ||
    epoch!=context->reset_epoch || id<=full->last_camera_frame_id || !scumm_ui_viewport_matches(ui,context)){
  qobject_unref(object);error_setg(errp,"SCUMM_FULL: invalid or stale camera frame");return;
 }
 ScummCameraActor actors[256];ScummCameraEnvironment env;
 if(!scumm_full_camera_environment(full,cpu->env.version,cpu->env.dialect,true,&env,actors)){
  qobject_unref(object);error_setg(errp,"SCUMM_FULL: camera frame room context unavailable");return;
 }
 ScummCameraResult sync,plan;
 if(scumm_camera_plan(&context->current,&env,SCUMM_CAMERA_FRAME_VAR_SYNC,0,&sync)!=SCUMM_CAMERA_PLAN_READY ||
    scumm_camera_plan_capture(&context->current,&env,SCUMM_CAMERA_FRAME_TICK,0,
      (cpu->env.mask&SCUMM_OBS_SCENE)!=0,&plan)!=SCUMM_CAMERA_PLAN_READY ||
    plan.effects.scroll_script_calls){
  qobject_unref(object);error_setg(errp,"SCUMM_FULL: camera frame dependency unavailable");return;
 }
 ObjectInventoryHeadlessUI *u=&ui->ui;
 int32_t start=plan.after.screen_start_strip;
 int64_t end=(int64_t)start+context->profile.strip_count-1;
 if(!context->profile.strip_count_known || context->profile.strip_count<=0 || start<0 || end>=u->strip_count ||
    ((u->screen_start_strip!=(unsigned)start || u->screen_end_strip!=(unsigned)end) && u->generation==UINT64_MAX)){
  qobject_unref(object);error_setg(errp,"SCUMM_FULL: camera viewport unavailable");return;
 }
 unsigned old_start=u->screen_start_strip,old_end=u->screen_end_strip;uint64_t old_ui_generation=u->generation;
 int32_t index=sync.effects.camera_pos_variable,old_position=full->vars[index];
 full->vars[index]=sync.effects.camera_pos_value;
 context->current=plan.after;
 if(old_start!=(unsigned)start || old_end!=(unsigned)end){u->screen_start_strip=start;u->screen_end_strip=end;u->generation++;}
 full->last_camera_frame_id=id;
 scumm_event3_camera_frame(cpu,epoch,id,&plan,old_position,full->vars[index],old_start,old_end,u->screen_start_strip,u->screen_end_strip,old_ui_generation,u->generation);
 qobject_unref(object);
}

static void set_full_clock(Object *obj,const char *text,Error **errp)
{
 if(!stopped(obj,errp))return;
 ScummCPU *cpu=SCUMM_CPU(obj);
 if(!cpu->env.full_mode || !cpu->full.scheduler_enabled || cpu->env.state.status==S_FAULT || cpu->env.state.status==S_BLOCKED || !text || strlen(text)>1024){error_setg(errp,"SCUMM_FULL: invalid clock input");return;}
 Error *local=NULL;QObject *object=qobject_from_json(text,&local);
 if(!object){error_propagate(errp,local);return;}
 QDict *dict=qobject_to(QDict,object);uint64_t epoch,id,delta;
 QNum *en=dict?qobject_to(QNum,qdict_get(dict,"epoch")):NULL;
 QNum *in=dict?qobject_to(QNum,qdict_get(dict,"id")):NULL;
 QNum *dn=dict?qobject_to(QNum,qdict_get(dict,"delta")):NULL;
 if(!dict || qdict_size(dict)!=3 || !en || !in || !dn || !qnum_get_try_uint(en,&epoch) || !qnum_get_try_uint(in,&id) || !qnum_get_try_uint(dn,&delta) ||
    epoch!=cpu->full.clock_epoch || id<=cpu->full.last_clock_id || delta>15){qobject_unref(object);error_setg(errp,"SCUMM_FULL: invalid or stale clock input");return;}
 FullTimeState staged[SCUMM_SCHED_MAX_SLOTS];bool affected[SCUMM_SCHED_MAX_SLOTS]={0};
 int32_t old_delay[SCUMM_SCHED_MAX_SLOTS]={0};unsigned old_status[SCUMM_SCHED_MAX_SLOTS]={0};
 for(unsigned slot=1;slot<cpu->scheduler->slot_capacity;slot++){
  ScummSchedSlot *entry=&cpu->scheduler->slots[slot];if(entry->status!=SCUMM_SLOT_WAITING)continue;
  uint32_t view=scumm_full_script_view(cpu,entry->script_id);FullTimeIdentity identity={view,view,entry->starts};
  FullTimeRequest request={.version=cpu->env.version,.dialect=cpu->env.dialect,.elapsed_amount=delta,.identity=identity};
  if(full_time_state_init(&staged[slot],cpu->env.version,cpu->env.dialect,FULL_TIME_PAUSED,entry->delay,identity)!=FULL_TIME_OK ||
     full_time_decrease_delay(&staged[slot],&request).code!=FULL_TIME_OK){qobject_unref(object);error_setg(errp,"SCUMM_FULL: clock transition rejected");return;}
  affected[slot]=true;old_delay[slot]=entry->delay;old_status[slot]=entry->status;
 }
 cpu->full.last_clock_id=id;
 for(unsigned slot=1;slot<cpu->scheduler->slot_capacity;slot++)if(affected[slot]){
  ScummSchedSlot *entry=&cpu->scheduler->slots[slot];
  entry->delay=staged[slot].delay;if(staged[slot].status==FULL_TIME_RUNNING)entry->status=SCUMM_SLOT_RUNNABLE;
 }
 for(unsigned slot=1;slot<cpu->scheduler->slot_capacity;slot++)if(affected[slot]){
  ScummSchedSlot *entry=&cpu->scheduler->slots[slot];
  if(old_delay[slot]!=entry->delay || old_status[slot]!=entry->status)
   scumm_event3_clock(cpu,epoch,id,delta,slot,old_delay[slot],entry->delay,old_status[slot],entry->status);
 }
 qobject_unref(object);
}

static char *get_full_scheduler(Object *obj, Error **errp)
{
  ScummCPU *cpu = SCUMM_CPU(obj);
  if (!stopped(obj, errp)) return NULL;
  if (!cpu->env.full_mode || !cpu->full.scheduler_enabled) {
    error_setg(errp, "SCUMM_FULL: scheduler is not enabled");
    return NULL;
  }
  GString *json = g_string_new(NULL);
  g_string_append_printf(json, "{\"schema\":\"fdisbull-scumm-full-scheduler-1\",\"catalog_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"cycle\":%" PRIu64
      ",\"pass_active\":%s,\"active_slot\":%u,\"scan_index\":%u,\"clock_epoch\":%" PRIu64 ",\"last_clock_id\":%" PRIu64 ",\"slots\":[",
      cpu->full_catalog_sha256,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,cpu->scheduler->cycle, cpu->root_pass_active ? "true" : "false", cpu->active_slot, cpu->scan_index,cpu->full.clock_epoch,cpu->full.last_clock_id);
  for (unsigned n = 1; n < cpu->scheduler->slot_capacity; ++n) {
    ScummSchedSlot *slot = &cpu->scheduler->slots[n];
    uint32_t view = slot->starts ? scumm_full_script_view(cpu, slot->script_id) : 0;
    g_string_append_printf(json, "%s{\"slot\":%u,\"script_id\":%u,\"view_id\":%u,\"status\":%u,\"pc\":%u,\"delay\":%d,\"retired_global\":%" PRIu64 ",\"generation\":%" PRIu64 "}",
                           n > 1 ? "," : "", n, slot->script_id, view, slot->status, slot->pc, slot->delay, slot->retired, slot->starts);
  }
  g_string_append(json, "]}");
  return g_string_free(json, false);
}

static char *get_root_state(Object *obj, Error **errp) {
  ScummCPU *c = SCUMM_CPU(obj);
  if (!stopped(obj, errp))
    return NULL;
  if (c->env.full_mode && c->full.scheduler_enabled) {
    error_setg(errp, "SCUMM_FULL: use scumm-full-scheduler-json");
    return NULL;
  }
  if (!c->root_enabled)
    return g_strdup("{\"enabled\":false}");
  if (c->env.multiglobal) {
    GString *json = g_string_new(NULL);
    g_string_append_printf(json, "{\"enabled\":true,\"multi_global\":true,\"cycle\":%" PRIu64
      ",\"pass_active\":%s,\"active_slot\":%u,\"scan_index\":%u,\"retired_is_global\":true,\"slots\":[",
      c->scheduler->cycle, c->root_pass_active ? "true" : "false", c->active_slot, c->scan_index);
    for (unsigned i = 1; i < c->scheduler->slot_capacity; ++i) {
      ScummSchedSlot *slot = &c->scheduler->slots[i];
      if (i > 1) g_string_append_c(json, ',');
      g_string_append_printf(json, "{\"slot\":%u,\"script_id\":%u,\"status\":%u,\"pc\":%u,\"retired\":%" PRIu64 ",\"generation\":%" PRIu64 "}",
                             i, slot->script_id, slot->status, slot->pc, slot->retired, slot->starts);
    }
    g_string_append(json, "]}");
    return g_string_free(json, false);
  }
  ScummSchedSlot *p = &c->scheduler->slots[1];
  return g_strdup_printf(
      "{\"enabled\":true,\"slot\":1,\"script_id\":%u,"
      "\"code_sha256\":\"%s\",\"manifest_sha256\":\"%s\","
      "\"cycle\":%" PRIu64 ",\"pass_active\":%s,\"status\":%u,"
      "\"pc\":%u,\"retired\":%" PRIu64 "}",
      p->script_id, c->sha256, c->bank->manifest_sha256, c->scheduler->cycle,
      c->root_pass_active ? "true" : "false", p->status, p->pc, p->retired);
}
static char *get_room_state(Object *obj, Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);
 if(!stopped(obj,errp))return NULL;
 if(!cpu->room.enabled)return g_strdup("{\"enabled\":false}");
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-v2-room-transition-native-1\","
  "\"enabled\":true,\"scope\":\"initial-headless-empty-room\",\"full_engine_transition\":false,\"rendering_initialized\":false,\"phase\":\"%s\",\"target_room\":%u,\"target_sha256\":\"%s\","
  "\"caller_script\":%u,\"caller_pc\":%u,\"current_room\":%u,\"object_count\":%u,"
  "\"entry_offset\":%u,\"entry_size\":%u,\"entry_sha256\":\"%s\","
  "\"complete\":%s,\"blocked_reason\":\"%s\",\"admitted\":%s,\"parsed\":%s,"
  "\"setup\":%s,\"published\":%s,\"entry_called\":%s,\"global5_called\":%s,\"objects\":[",
  scumm_room_phase(cpu->room.phase),cpu->room.target,cpu->room.target_sha256,
  cpu->room.caller_script,cpu->room.caller_pc,cpu->runtime.current_room,cpu->room.object_count,
  cpu->room.entry_offset,cpu->room.entry_size,cpu->room.entry_sha256,
  cpu->room.complete?"true":"false",scumm_room_block_reason(cpu->room.blocked),
  cpu->room.admitted?"true":"false",cpu->room.parsed?"true":"false",
  cpu->room.setup?"true":"false",cpu->room.published?"true":"false",
  cpu->room.entry_called?"true":"false",cpu->room.global5_called?"true":"false");
 for(unsigned i=0;i<cpu->room.object_count;i++)
  g_string_append_printf(json,"%s{\"id\":%u,\"obim_offset\":%u,\"obcd_offset\":%u,\"obcd_size\":%u}",
   i?",":"",cpu->room.objects[i].id,cpu->room.objects[i].obim_offset,
   cpu->room.objects[i].obcd_offset,cpu->room.objects[i].obcd_size);
 g_string_append_c(json, ']');
 if (cpu->objects_enabled) {
  g_string_append_printf(json, ",\"objects_initialized\":%s,\"geometry_initialized\":%s,"
   "\"dependencies_initialized\":%s,\"actors_initialized\":%s,\"image_offset\":%u,"
   "\"full_redraw\":%s,\"box_count\":%u,\"matrix_sha256\":\"%s\",\"box_flags\":[",
   cpu->room.objects_initialized?"true":"false",cpu->room.geometry_initialized?"true":"false",
   cpu->room.dependencies_initialized?"true":"false",cpu->room.actors_initialized?"true":"false",
   cpu->room.image_offset,(cpu->env.full_mode && cpu->full.room_owned_context?cpu->full.room_owned_context->current.full_redraw:cpu->runtime.full_redraw)?"true":"false",cpu->room.box_count,
   cpu->room.matrix_sha256);
  for(unsigned i=0;i<cpu->room.box_count;i++)
   g_string_append_printf(json,"%s%u",i?",":"",cpu->room.box_flags[i]);
  g_string_append(json,"],\"sound_ids\":[");
  for(unsigned i=0;i<cpu->room.sound_count;i++)
   g_string_append_printf(json,"%s%u",i?",":"",cpu->room.sound_ids[i]);
  g_string_append(json,"],\"script_ids\":[");
  for(unsigned i=0;i<cpu->room.script_count;i++)
   g_string_append_printf(json,"%s%u",i?",":"",cpu->room.script_ids[i]);
  g_string_append(json,"],\"actor_visible\":[");
  for(unsigned i=1;i<SCUMM_ACTORS;i++)
   g_string_append_printf(json,"%s%s",i>1?",":"",cpu->room.actors_initialized?
                          (cpu->room.actor_visible[i]?"true":"false"):"null");
  g_string_append(json,"],\"live_objects\":[");
  for(unsigned i=0;i<cpu->room.live_object_count;i++) {
   ScummLiveRoomObject *o=&cpu->room.live_objects[i];
   g_string_append_printf(json,"%s{\"directory_index\":%u,\"local_slot\":%u,\"id\":%u,"
    "\"obim_offset\":%u,\"obcd_offset\":%u,\"obcd_size\":%u,"
    "\"x\":%u,\"y\":%u,\"width\":%u,\"height\":%u,\"parent\":%u,"
    "\"parent_state\":%u,\"walk_x\":%u,\"walk_y\":%u,\"direction\":%u,"
    "\"global_owner\":%u,\"global_state\":%u,\"local_draw_state_initialized\":false}",
    i?",":"",i,i+1,o->id,o->obim_offset,o->obcd_offset,o->obcd_size,o->x,o->y,o->width,
    o->height,o->parent,o->parent_state,o->walk_x,o->walk_y,o->direction,
    cpu->global_owner[o->id],cpu->global_state[o->id]);
  }
  g_string_append_c(json,']');
 }
 g_string_append_c(json,'}');
 return g_string_free(json,false);
}
static char *get_objects(Object *obj, Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);
 if(!stopped(obj,errp))return NULL;
 if(!cpu->objects_enabled)return g_strdup("{\"enabled\":false}");
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-v2-objects-1\",\"enabled\":true,"
  "\"count\":%u,\"receipt_sha256\":\"%s\",\"index_sha256\":\"%s\",\"objects\":[",
  cpu->global_object_count,cpu->bank->source_receipt_sha256,cpu->bank->index_sha256);
 for(unsigned i=0;i<cpu->global_object_count;i++)
  g_string_append_printf(json,"%s{\"id\":%u,\"owner\":%u,\"state\":%u}",
    i?",":"",i,cpu->global_owner[i],cpu->global_state[i]);
 g_string_append(json,"]}");
 return g_string_free(json,false);
}
static void set_clear(Object *obj,bool value,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);
 if(!stopped(obj,errp))return;
 if(!value){error_setg(errp,"observation clear requires true");return;}
 if(!control_available(c,errp))return;
 scumm_trace_clear(c->trace);
 scumm_event3_clear(c);
 memset(&c->observation_pending,0,sizeof(c->observation_pending));
 c->trace->control_generation++;
}
static bool get_events3_enabled(Object *obj,Error **errp)
{if(!stopped(obj,errp))return false;return SCUMM_CPU(obj)->env.events3;}
static void set_events3_enabled(Object *obj,bool value,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);
 if(!stopped(obj,errp)||!control_available(c,errp))return;
 if(c->env.full_mode&&!value){error_setg(errp,"SCUMM_FULL: events-3 is required for this profile");return;}
 if(value&&!c->event3)c->event3=scumm_event3_new(c->trace->epoch);
 c->env.events3=value;c->trace->control_generation++;
}
static char *get_events3(Object *obj,Error **errp)
{if(!stopped(obj,errp))return NULL;return scumm_event3_json(SCUMM_CPU(obj));}
static void json_bytes(GString *j,const uint8_t *bytes,size_t count)
{
 g_string_append_c(j,'"');
 for(size_t n=0;n<count;n++)g_string_append_printf(j,"%02x",bytes[n]);
 g_string_append_c(j,'"');
}
static void json_source(GString *j,const ScummCPU *c)
{
 g_string_append_printf(j,"{\"version\":%u,\"code_sha256\":\"%s\",\"code_size\":%u,"
  "\"profile\":\"%s\",\"manifest_sha256\":\"%s\","
  "\"source_receipt_sha256\":\"%s\",\"script_id\":%u}",
  c->env.version,c->sha256,c->env.code_size,
  c->env.multiglobal?"amiga-v2-multiglobal":c->runtime.enabled?"amiga-v2-isolated":"none",
  c->bank?c->bank->manifest_sha256:"",c->bank?c->bank->source_receipt_sha256:"",
  c->env.multiglobal?c->env.active_script:c->runtime.script_id);
 if(c->room.enabled && c->env.active_script >= 256) {
  unsigned id=c->env.active_script-256;
  g_string_truncate(j,j->len-1);
  g_string_append_printf(j, ",\"source_kind\":\"room_entry\",\"room_id\":%u,"
   "\"room_sha256\":\"%s\",\"body_offset\":%u}", id,
   c->bank->sha256[S_RES_ROOM][id],c->room_entry_offset[id]);
 }
}
static void json_observation(GString *j,const ScummTrace *t)
{
 g_string_append_printf(j,"{\"mask\":%u,\"capacity\":%u,\"count\":%u,"
  "\"sequence\":%" PRIu64 ",\"eligible\":[%" PRIu64 ",%" PRIu64 "],"
  "\"stored\":[%" PRIu64 ",%" PRIu64 "],\"dropped\":[%" PRIu64 ",%" PRIu64 "],"
  "\"helper_calls\":%" PRIu64 "}",t->mask,t->capacity,t->count,t->sequence,
  t->eligible[0],t->eligible[1],t->stored[0],t->stored[1],
  t->dropped[0],t->dropped[1],t->helper_calls);
}
static void json_actor(GString *j,const ScummCPU *c,const ScummActor *a,unsigned id)
{
 g_assert(a->name_pc<=c->root_code_size&&a->name_size<=c->root_code_size-a->name_pc);
 g_string_append_printf(j,"{\"id\":%u,\"bound\":%u,\"x\":%u,\"y\":%u,\"room\":%u,"
  "\"costume\":%u,\"sound\":%u,\"talk_color\":%u,\"name\":{\"pc\":%u,"
  "\"size\":%u,\"bytes\":",id,a->bound,a->x,a->y,a->room,a->costume,a->sound,
  a->talk_color,a->name_pc,a->name_size);
 json_bytes(j,c->code+a->name_pc,a->name_size);
 if(c->env.multiglobal && a->name_size)
  g_string_append_printf(j, ",\"script_id\":%u,\"code_sha256\":\"%s\"",
                         c->runtime.script_id,c->script_hash[c->runtime.script_id]);
 g_string_append(j,"},\"palette\":[");
 for(unsigned p=0;p<32;p++){
  if(p)g_string_append_c(j,',');
  if(a->palette_known[p])g_string_append_printf(j,"%u",a->palette[p]);
  else g_string_append(j,"null");
 }
 g_string_append(j,"]}");
}
static void json_verb(GString *j,const ScummCPU *c,const ScummVerb *v,unsigned slot)
{
 g_assert(slot<SCUMM_VERBS&&v->name_pc<=c->root_code_size&&
          v->name_size<=c->root_code_size-v->name_pc);
 g_string_append_printf(j,"{\"slot\":%u,\"id\":%u,\"x\":%u,\"y\":%u,"
  "\"color\":%u,\"hicolor\":%u,\"dimcolor\":%u,\"type\":%u,\"charset\":%u,"
  "\"mode\":%u,\"saveid\":%u,\"key\":%u,\"center\":%u,\"imgindex\":%u,\"prep\":%u,"
  "\"name\":{\"pc\":%u,\"size\":%u,\"bytes\":",slot,v->id,v->x,v->y,v->color,
  v->hicolor,v->dimcolor,v->type,v->charset,v->mode,v->saveid,v->key,v->center,
  v->imgindex,v->prep,v->name_pc,v->name_size);
 json_bytes(j,c->code+v->name_pc,v->name_size);
 if(c->env.multiglobal && v->name_size)
  g_string_append_printf(j, ",\"script_id\":%u,\"code_sha256\":\"%s\"",
                         c->runtime.script_id,c->script_hash[c->runtime.script_id]);
 g_string_append(j,"}}");
}
static void json_verbs(GString *j,const ScummCPU *c)
{
 g_string_append_c(j,'[');
 for(unsigned slot=0;slot<SCUMM_VERBS;slot++){
  if(slot)g_string_append_c(j,',');
  json_verb(j,c,&c->runtime.verbs[slot],slot);
 }
 g_string_append_c(j,']');
}
static void json_control(GString *j,const ScummControl *r,const ScummState *state)
{
 static const unsigned variable_ids[]={21,26,27,28,29,38};
 g_string_append_printf(j,"{\"user_state\":%u,\"user_put\":%u,\"cursor_visible\":%u,"
  "\"current_room\":%u,\"camera_mode\":%u,\"cutscene_active\":%u,"
  "\"saved_user_state\":%u,\"saved_cursor\":%u,\"saved_room\":%u,"
  "\"saved_camera_mode\":%u,\"override_pc\":%u,\"override_script\":%u,"
  "\"sentence_count\":%u,\"ui_revision\":%" PRIu64,
  r->user_state,r->user_put,r->cursor_visible,r->current_room,r->camera_mode,
  r->cutscene_active,r->saved_user_state,r->saved_cursor,r->saved_room,
  r->saved_camera_mode,r->override_pc,r->override_script,r->sentence_count,r->ui_revision);
 if(state)g_string_append_printf(j,",\"default_talk_color\":%u",state->default_talk_color);
 g_string_append(j,",\"vars\":{");
 for(unsigned n=0;n<G_N_ELEMENTS(variable_ids);n++)
  g_string_append_printf(j,"%s\"%u\":%u",n?",":"",variable_ids[n],r->vars[n]);
 g_string_append(j,"}}");
}
static void json_resource_fields(GString *j,const ScummResource *r,const char *sha256)
{
 g_string_append_printf(j,"\"size\":%u,\"available\":%s,\"resident\":%s,"
  "\"locked\":%s,\"sha256\":\"%s\"",r->size,r->available?"true":"false",
  r->resident?"true":"false",r->locked?"true":"false",sha256);
}
static void json_resources(GString *j,const ScummCPU *c)
{
 const ScummRuntime *r=&c->runtime;bool comma=false;
 g_string_append(j,"{\"counts\":{");
 for(unsigned type=0;type<SCUMM_RESOURCE_TYPES;type++)
  g_string_append_printf(j,"%s\"%s\":%u",type?",":"",resource_types[type],r->counts[type]);
 g_string_append(j,"},\"entries\":[");
 for(unsigned type=0;type<SCUMM_RESOURCE_TYPES;type++)
  for(unsigned id=0;id<r->counts[type];id++){
   const ScummResource *e=&r->resources[type][id];
   if(!e->available&&!e->resident&&!e->locked)continue;
   g_string_append_printf(j,"%s{\"type\":\"%s\",\"id\":%u,",comma?",":"",resource_types[type],id);
   json_resource_fields(j,e,c->bank?c->bank->sha256[type][id]:"");
   g_string_append_c(j,'}');comma=true;
  }
 g_string_append(j,"]}");
}
/* Canonical table digest is owner,state byte pairs in ascending object ID. */
static char *full_objects_digest(const ScummCPU *cpu)
{
 GChecksum *checksum=g_checksum_new(G_CHECKSUM_SHA256);
 for(size_t i=0;i<cpu->full.object_tables.count;i++){
  uint8_t pair[2]={cpu->full.object_tables.owner[i],cpu->full.object_tables.state[i]};
  g_checksum_update(checksum,pair,sizeof(pair));
 }
 char *result=g_strdup(g_checksum_get_string(checksum));g_checksum_free(checksum);return result;
}
/* Catalog order; each row is little-endian uint32 ID, uint32 view ID, then
 * one resident byte. This binds the current table, not just its input catalog. */
static char *full_resources_digest(const ScummCPU *cpu)
{
 GChecksum *sum=g_checksum_new(G_CHECKSUM_SHA256);
 for(uint32_t n=0;n<cpu->full.resource_count;n++){
  const ScummFullResource *resource=&cpu->full.resources[n];
  uint32_t id=resource->source.id,view=resource->view_id;
  uint8_t bytes[9]={id,id>>8,id>>16,id>>24,view,view>>8,view>>16,view>>24,resource->resident};
  g_checksum_update(sum,bytes,sizeof(bytes));
 }
 char *digest=g_strdup(g_checksum_get_string(sum));g_checksum_free(sum);return digest;
}
static bool full_resource_verify(const uint8_t *bytes,uint32_t size,const char *expected,void *opaque)
{
 g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 return actual && !strcmp(actual,expected);
}
/* Digest binds exactly the compact canonical state JSON emitted by the
 * portable authority, including its resource epoch and immutable hashes. */
static char *full_resource_context_snapshot(const ScummCPU *cpu,char **hash)
{
 size_t written=0;size_t capacity=1024u*1024u;char *json=g_malloc(capacity);
 if(!full_resource_snapshot_json(&cpu->full.resource_runtime,full_resource_verify,NULL,json,capacity,&written)){
  g_free(json);return NULL;
 }
 *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,(const uint8_t *)json,written);
 return json;
}
static char *full_actor_presentation_digest(const ScummCPU *cpu)
{
 const ActorPresentationContext *context=cpu->full.presentation_context;
 size_t size=actor_costume_presentation_snapshot_size(context->count);
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!actor_costume_presentation_snapshot_encode(context->current,context->count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_presentation(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const ActorPresentationContext *context=cpu->full.presentation_context;
 if(!cpu->env.full_mode || !context){error_setg(errp,"SCUMM_FULL: actor presentation is not enabled");return NULL;}
 g_autofree char *hash=full_actor_presentation_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: actor presentation snapshot failed");return NULL;}
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-presentation-1\",\"catalog_sha256\":\"%s\",\"actor_presentation_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"actors\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<context->count;n++)g_string_append_printf(json,"%s{\"id\":%zu,\"need_bg_reset\":%s}",n?",":"",n,context->current[n].need_bg_reset?"true":"false");
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *full_camera_digest(const ScummCPU *cpu)
{
 uint8_t bytes[SCUMM_CAMERA_SNAPSHOT_SIZE];if(!scumm_camera_snapshot_encode(cpu->full.camera_context,bytes,sizeof bytes))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_camera(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.camera_context){error_setg(errp,"SCUMM_FULL: camera context is not enabled");return NULL;}
 const ScummCameraContext *c=cpu->full.camera_context;const ScummCameraState *v=&c->current;g_autofree char *hash=full_camera_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: camera snapshot failed");return NULL;}
 return g_strdup_printf("{\"schema\":\"fdisbull-scumm-full-camera-1\",\"catalog_sha256\":\"%s\",\"camera_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"camera_epoch\":%" PRIu64 ",\"current_x\":%d,\"destination_x\":%d,\"screen_start_strip\":%d,\"left_trigger\":%d,\"right_trigger\":%d,\"mode\":%u,\"follow_actor\":%u,\"moving_to_actor\":%u,\"generation\":%" PRIu64 "}",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,c->reset_epoch,v->current_x,v->destination_x,v->screen_start_strip,v->left_trigger,v->right_trigger,v->mode,v->follow_actor,v->moving_to_actor,v->generation);
}
static char *full_ui_digest(const ScummCPU *cpu)
{
 const ScummUIContext *u=cpu->full.ui_context;size_t size=scumm_ui_snapshot_size(u);
 if(!size || !scumm_ui_viewport_matches(u,cpu->full.camera_context))return NULL;
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!scumm_ui_snapshot_encode(u,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_ui(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.ui_context){error_setg(errp,"SCUMM_FULL: UI context is not enabled");return NULL;}
 const ScummUIContext *context=cpu->full.ui_context;const ObjectInventoryHeadlessUI *u=&context->ui;
 g_autofree char *hash=full_ui_digest(cpu);if(!hash){error_setg(errp,"SCUMM_FULL: UI snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-ui-1\",\"catalog_sha256\":\"%s\",\"ui_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"ui_epoch\":%" PRIu64 ",\"ui_generation\":%" PRIu64 ",\"classic_hidden_profile\":true,\"background_needs_redraw\":%s,\"strip_count\":%u,\"screen_start_strip\":%u,\"screen_end_strip\":%u,\"object_draw_queue_count\":%u,\"object_redraw_count\":%u,\"object_strip_redraw_count\":%u,\"mouse_over_box\":%d,\"dirty_strips\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,u->epoch,u->generation,u->background_needs_redraw?"true":"false",u->strip_count,u->screen_start_strip,u->screen_end_strip,u->object_draw_queue_count,u->object_redraw_count,u->object_strip_redraw_count,u->mouse_over_box);
 for(unsigned n=0;n<u->strip_count;n++)g_string_append_printf(j,"%s%u",n?",":"",u->dirty_strips[n]);
 g_string_append(j,"]}");return g_string_free(j,false);
}
static bool full_text_sha256(const uint8_t *bytes,size_t size,char out[65],void *opaque)
{
 (void)opaque;g_autofree char *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 if(!hash)return false;memcpy(out,hash,65);return true;
}
static char *full_text_digest(const ScummCPU *cpu)
{
 uint8_t bytes[SCUMM_TEXT_SNAPSHOT_SIZE];
 if(!text_context_snapshot_encode(cpu->full.text_context,full_text_sha256,NULL,bytes,sizeof bytes))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_text(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.text_context){error_setg(errp,"SCUMM_FULL: text context is not enabled");return NULL;}
 const TextPrintState *t=&cpu->full.text_context->current;g_autofree char *hash=full_text_digest(cpu);
 g_autofree char *charset=g_compute_checksum_for_data(G_CHECKSUM_SHA256,t->charset,sizeof t->charset);
 if(!hash||!charset){error_setg(errp,"SCUMM_FULL: text snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-text-1\",\"catalog_sha256\":\"%s\",\"text_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"text_epoch\":%" PRIu64 ",\"text_generation\":%" PRIu64 ",\"actor_to_print\":%u,\"xpos\":%d,\"ypos\":%d,\"right\":%d,\"center\":%s,\"overhead\":%s,\"has_source\":%s,\"charset_sha256\":\"%s\",\"source\":",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,t->epoch,t->generation,t->actor_to_print,t->xpos,t->ypos,t->right,t->center?"true":"false",t->overhead?"true":"false",t->has_source?"true":"false",charset);
 if(t->has_source){const TextLogicSource *v=&t->source;g_string_append_printf(j,"{\"kind\":%u,\"resource_kind\":%u,\"view_id\":%u,\"resource_id\":%u,\"entry_id\":%u,\"body_offset\":%u,\"body_size\":%u,\"code_sha256\":\"%s\",\"resource_sha256\":\"%s\"}",v->kind,v->resource_kind,v->id,v->resource_id,v->entry_id,v->body_offset,v->body_size,v->code_sha256,v->resource_sha256);}else g_string_append(j,"null");
 g_string_append_printf(j,",\"instruction_pc\":%u,\"text_start\":%u,\"text_size\":%u,\"source_slot\":%u,\"source_slot_generation\":%" PRIu64 "}",t->has_source?t->instruction_pc:0,t->has_source?t->text_start:0,t->has_source?t->text_size:0,t->has_source?t->source_slot:0,t->has_source?t->source_slot_generation:0);
 return g_string_free(j,false);
}
static char *full_dialog_digest(const ScummCPU *cpu)
{
 const DialogContext *d=cpu->full.dialog_context;size_t size=dialog_snapshot_size(d);
 if(!size)return NULL;g_autofree uint8_t *bytes=g_malloc(size);
 if(!dialog_snapshot_encode(d,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *full_audio_talk_digest(const ScummCPU *cpu)
{
 uint8_t bytes[AUDIO_TALK_SNAPSHOT_SIZE];
 if(!cpu->full.audio_talk_enabled||!audio_talk_snapshot_encode(&cpu->full.audio_talk,bytes,sizeof bytes))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_audio_talk(Object *obj,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!c->env.full_mode||!c->full.audio_talk_enabled){error_setg(errp,"SCUMM_FULL: audio talk is not enabled");return NULL;}
 g_autofree char *hash=full_audio_talk_digest(c);if(!hash){error_setg(errp,"SCUMM_FULL: audio talk snapshot failed");return NULL;}
 const AudioTalkState *a=&c->full.audio_talk;
 return g_strdup_printf("{\"schema\":\"fdisbull-scumm-full-audio-talk-1\",\"catalog_sha256\":\"%s\",\"audio_talk_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"audio_talk_epoch\":%" PRIu64 ",\"audio_talk_generation\":%" PRIu64 ",\"digi_mode\":%u,\"handle_state\":%u}",c->full_catalog_sha256,hash,c->trace->epoch,c->trace->control_generation,c->env.state.retired,c->env.state.pc,c->env.view_id,a->epoch,a->generation,a->digi_mode,a->handle_state);
}
static char *get_full_dialog(Object *obj,Error **errp)
{
 ScummCPU *c=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const DialogContext *d=c->full.dialog_context;
 if(!c->env.full_mode||!d){error_setg(errp,"SCUMM_FULL: dialog context is not enabled");return NULL;}
 g_autofree char *hash=full_dialog_digest(c);if(!hash){error_setg(errp,"SCUMM_FULL: dialog snapshot failed");return NULL;}
 const DialogProfile *p=&d->profile;const NarratorMessage *m=&d->message;const TextUIState *u=&d->ui;
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-dialog-1\",\"catalog_sha256\":\"%s\",\"dialog_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"dialog_epoch\":%" PRIu64 ",",c->full_catalog_sha256,hash,c->trace->epoch,c->trace->control_generation,c->env.state.retired,c->env.state.pc,c->env.view_id,d->epoch);
 g_string_append_printf(j,"\"profile\":{\"version\":%u,\"dialect\":%u,\"maniac\":%u,\"demo\":%u,\"old256\":%u,\"color16\":%u,\"platform_profile\":%u,\"plain_ltr\":%u,\"plain_conversion\":%u,\"enhancements_disabled\":%u,\"translation_disabled\":%u,\"screen_width\":%u,\"screen_top\":%d,\"screen_id\":%u,\"strip_count\":%u,\"screen_topline\":%d,\"screen_height\":%d,\"catalog_sha256\":\"%s\"},",p->version,p->dialect,p->maniac,p->demo,p->old256,p->color16,p->platform_profile,p->plain_ltr,p->plain_conversion,p->enhancements_disabled,p->translation_disabled,p->screen_width,p->screen_top,p->screen_id,p->strip_count,p->screen_topline,p->screen_height,p->catalog_sha256);
 g_string_append_printf(j,"\"message\":{\"generation\":%" PRIu64 ",\"have_msg\":%d,\"talk_delay\":%d,\"msg_count\":%d,\"buffer_pos\":%d,\"v1_talking_actor\":%d,\"renderer_start_left\":%d,\"renderer_charset_id\":%d,\"keep_text\":%s,\"have_actor_speech_msg\":%s,\"charset_color\":%u,\"renderer_color\":%u,\"string_slot_color\":%u,\"default_text_speed\":%u,\"charset_disable_offsets_x\":%s,\"renderer_center\":%s,\"force_2byte_height\":%s},",m->generation,m->have_msg,m->talk_delay,m->msg_count,m->buffer_pos,m->v1_talking_actor,m->renderer_start_left,m->renderer_charset_id,m->keep_text?"true":"false",m->have_actor_speech_msg?"true":"false",m->charset_color,m->renderer_color,m->string_slot_color,m->default_text_speed,m->charset_disable_offsets_x?"true":"false",m->renderer_center?"true":"false",m->force_2byte_height?"true":"false");
 g_string_append_printf(j,"\"ui\":{\"generation\":%" PRIu64 ",\"has_mask\":%s,\"post_gui_mask\":%s,\"first_char\":%s,\"focus_active\":%s,\"text_screen\":%u,\"left\":%d,\"top\":%d,\"right\":%d,\"next_left\":%d,\"next_top\":%d,\"text_rect\":[%d,%d,%d,%d],\"focus\":[%d,%d,%d,%d]},\"top\":[",u->generation,u->has_mask?"true":"false",u->post_gui_mask?"true":"false",u->first_char?"true":"false",u->focus_active?"true":"false",u->text_screen,u->left,u->top,u->right,u->next_left,u->next_top,u->text_rect.left,u->text_rect.top,u->text_rect.right,u->text_rect.bottom,u->focus.left,u->focus.top,u->focus.right,u->focus.bottom);
 for(unsigned n=0;n<p->strip_count;n++)g_string_append_printf(j,"%s%d",n?",":"",d->top[n]);g_string_append(j,"],\"bottom\":[");
 for(unsigned n=0;n<p->strip_count;n++)g_string_append_printf(j,"%s%d",n?",":"",d->bottom[n]);g_string_append(j,"]}");return g_string_free(j,false);
}
static char *full_audio_digest(const ScummCPU *cpu)
{
 uint8_t bytes[203];if(!audio_logic_snapshot_encode(&cpu->full.audio_context->current,bytes,sizeof bytes))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_audio(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.audio_context){error_setg(errp,"SCUMM_FULL: audio context is not enabled");return NULL;}
 const AudioLogicState *a=&cpu->full.audio_context->current;g_autofree char *hash=full_audio_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: audio snapshot failed");return NULL;}
 const char *dialect=a->dialect==ACTOR_LOGIC_NES?"nes":a->dialect==ACTOR_LOGIC_C64?"c64":"classic";
 GString *j=g_string_new(NULL);g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-audio-1\",\"catalog_sha256\":\"%s\",\"audio_state_sha256\":\"%s\",\"version\":%u,\"dialect\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"audio_epoch\":%" PRIu64 ",\"audio_generation\":%" PRIu64 ",\"last_operation\":%" PRIu64 ",\"queue_pos\":%u,\"external_uncertain\":%s,\"last_sound\":%u,\"cd_sound\":%d,\"music_timer\":%d,\"replacement_start\":%u,\"queue\":[",cpu->full_catalog_sha256,hash,a->version,dialect,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,a->reset_epoch,a->generation,a->last_operation,a->queue_pos,a->external_uncertain?"true":"false",a->last_sound,a->cd_sound,a->music_timer,a->replacement_start);
 for(unsigned n=0;n<10;n++){const AudioQueueEntry *q=&a->queue[n];g_string_append_printf(j,"%s{\"sound\":%d,\"offset\":%d,\"channel\":%d,\"flags\":%d,\"freq\":%d,\"pan\":%d,\"volume\":%d}",n?",":"",q->sound,q->offset,q->channel,q->flags,q->freq,q->pan,q->volume);}
 g_string_append(j,"]}");return g_string_free(j,false);
}
static bool object_digest_bytes(const uint8_t *bytes,size_t size,char out[65],void *opaque)
{g_autofree char *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);if(!hash)return false;g_strlcpy(out,hash,65);return true;}
static char *full_object_context_digest(const ScummCPU *cpu)
{
 const ObjectContextRuntime *context=cpu->full.object_context;size_t count=cpu->full.object_tables.count;
 size_t size=object_context_snapshot_v3_size(context,count);if(!size)return NULL;g_autofree uint8_t *bytes=g_malloc(size);
 if(!object_context_snapshot_v3_encode(context,cpu->full.object_tables.owner,cpu->full.object_tables.state,count,object_digest_bytes,NULL,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_object_context(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.object_context){error_setg(errp,"SCUMM_FULL: object context is not enabled");return NULL;}
 ObjectContextCheckpoint cp={cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id};
 char *json=object_context_json(cpu->full.object_context,cpu->full.object_tables.owner,cpu->full.object_tables.state,cpu->full.object_tables.count,cp,object_digest_bytes,NULL);
 if(!json)error_setg(errp,"SCUMM_FULL: object context snapshot failed");return json;
}
static char *full_actor_v0_digest(const ScummCPU *cpu)
{
 const ActorV0Context *context=cpu->full.v0_context;size_t size=actor_v0_context_snapshot_size(context->count);
 g_autofree uint8_t *bytes=g_malloc(size);if(!actor_v0_context_snapshot_encode(context->current,context->count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_v0(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;const ActorV0Context *ctx=cpu->full.v0_context;
 if(!cpu->env.full_mode || !ctx){error_setg(errp,"SCUMM_FULL: v0 actor state is not enabled");return NULL;}
 g_autofree char *hash=full_actor_v0_digest(cpu);if(!hash){error_setg(errp,"SCUMM_FULL: v0 actor snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-actor-v0-1\",\"catalog_sha256\":\"%s\",\"actor_v0_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"actors\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<ctx->count;n++){
  const ActorV0Extra *r=&ctx->current[n];const ActorCostumeData *d=&r->costume.channels;
  g_string_append_printf(j,"%s{\"id\":%zu,\"costume\":{\"needs_init\":%s,\"anim_counter\":%u,\"sound_counter\":%u,\"sound_pos\":%u,\"stopped\":%u,\"command\":%u,\"new_command\":%u,\"anim_type\":[",n?",":"",n,d->needs_init?"true":"false",d->anim_counter,d->sound_counter,d->sound_pos,d->stopped,r->costume.command,r->costume.new_command);
  for(unsigned k=0;k<16;k++)g_string_append_printf(j,"%s%u",k?",":"",d->anim_type[k]);g_string_append(j,"]");
  for(unsigned a=0;a<4;a++){const uint16_t *v=a==0?d->current:a==1?d->start:a==2?d->end:d->frame;g_string_append_printf(j,",\"%s\":[",a==0?"current":a==1?"start":a==2?"end":"frame");for(unsigned k=0;k<16;k++)g_string_append_printf(j,"%s%u",k?",":"",v[k]);g_string_append(j,"]");}
  g_string_append(j,",\"repeat_new\":[");for(unsigned k=0;k<8;k++)g_string_append_printf(j,"%s%d",k?",":"",r->costume.repeat_new[k]);g_string_append(j,"],\"flipped\":[");for(unsigned k=0;k<8;k++)g_string_append_printf(j,"%s%s",k?",":"",r->costume.flipped[k]?"true":"false");
  g_string_append(j,"]},\"walk\":{\"queue\":[");for(unsigned k=0;k<16;k++)g_string_append_printf(j,"%s%u",k?",":"",r->walk.queue[k]);g_string_append_printf(j,"],\"index\":%u,\"history\":[",r->walk.index);for(unsigned k=0;k<r->walk.history_count;k++)g_string_append_printf(j,"%s%u",k?",":"",r->walk.history[k]);g_string_append_printf(j,"],\"new_box_entered\":%s}}",r->walk.new_box_entered?"true":"false");
 }
 g_string_append(j,"]}");return g_string_free(j,false);
}
static char *full_actor_show_scale_digest(const ScummCPU *cpu)
{
 const ActorShowScaleContext *context=cpu->full.show_scale_context;
 size_t size=actor_show_scale_snapshot_size(context->count);
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!actor_show_scale_snapshot_encode(context->current,context->count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_show_scale(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const ActorShowScaleContext *context=cpu->full.show_scale_context;
 if(!cpu->env.full_mode || !context){error_setg(errp,"SCUMM_FULL: actor show scale is not enabled");return NULL;}
 g_autofree char *hash=full_actor_show_scale_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: actor show scale snapshot failed");return NULL;}
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-show-scale-1\",\"catalog_sha256\":\"%s\",\"actor_show_scale_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"actors\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<context->count;n++)g_string_append_printf(json,"%s{\"id\":%zu,\"scale_x\":%u,\"scale_y\":%u}",n?",":"",n,context->current[n].x,context->current[n].y);
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *full_actor_geometry_digest(const ScummCPU *cpu)
{
 const ActorGeometryContext *geometry=cpu->full.geometry_context;
 size_t size=actor_geometry_context_snapshot_size(geometry);if(!size)return NULL;
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!actor_geometry_context_snapshot_encode(geometry,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_geometry(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const ActorGeometryContext *geometry=cpu->full.geometry_context;
 if(!cpu->env.full_mode || !geometry){error_setg(errp,"SCUMM_FULL: actor geometry is not enabled");return NULL;}
 g_autofree char *hash=full_actor_geometry_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: actor geometry snapshot failed");return NULL;}
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-geometry-1\",\"catalog_sha256\":\"%s\",\"actor_geometry_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"room_id\":%u,\"resource_id\":%u,\"resource_view_id\":%u,\"room_generation\":%" PRIu64 ",\"resource_generation\":%" PRIu64 ",\"resource_sha256\":\"%s\",\"box_count\":%u,\"flags\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,geometry->room,geometry->resource_id,geometry->resource_view_id,geometry->room_generation,geometry->resource_generation,geometry->resource_sha256,geometry->box_count);
 for(unsigned n=0;n<geometry->box_count;n++)g_string_append_printf(json,"%s%u",n?",":"",geometry->flags[n]);
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *full_actor_costume_digest(const ScummCPU *cpu)
{
 const ActorCostumeContext *context=cpu->full.costume_context;
 size_t size=actor_costume_live_snapshot_size(context->count);
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!actor_costume_live_snapshot_encode(context->current,context->count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static void append_u16_array(GString *json,const uint16_t *values)
{
 g_string_append_c(json,'[');for(unsigned i=0;i<16;i++)g_string_append_printf(json,"%s%u",i?",":"",values[i]);g_string_append_c(json,']');
}
static char *get_full_actor_costume(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const ActorCostumeContext *context=cpu->full.costume_context;
 if(!cpu->env.full_mode || !context){error_setg(errp,"SCUMM_FULL: actor costume state is not enabled");return NULL;}
 g_autofree char *hash=full_actor_costume_digest(cpu);
 if(!hash){error_setg(errp,"SCUMM_FULL: actor costume snapshot failed");return NULL;}
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-costume-state-1\",\"snapshot_version\":2,\"catalog_sha256\":\"%s\",\"actor_costume_state_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"actors\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<context->count;n++){
  const ActorCostumeLive *row=&context->current[n];const ActorCostumeData *data=&row->data;
  g_string_append_printf(json,"%s{\"id\":%zu,\"needs_init\":%s,\"anim_counter\":%u,\"sound_counter\":%u,\"sound_pos\":%u,\"stopped\":%u,\"anim_progress\":%u,\"frame_byte\":%u,\"anim_type\":[",n?",":"",n,data->needs_init?"true":"false",data->anim_counter,data->sound_counter,data->sound_pos,data->stopped,row->anim_progress,row->frame_byte);
  for(unsigned k=0;k<16;k++)g_string_append_printf(json,"%s%u",k?",":"",data->anim_type[k]);
  g_string_append(json,"],\"current\":");append_u16_array(json,data->current);
  g_string_append(json,",\"start\":");append_u16_array(json,data->start);
  g_string_append(json,",\"end\":");append_u16_array(json,data->end);
  g_string_append(json,",\"frame\":");append_u16_array(json,data->frame);g_string_append_c(json,'}');
 }
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *get_full_resource_context(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);g_autofree char *hash=NULL,*snapshot=NULL;
 if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.resource_context_enabled){error_setg(errp,"SCUMM_FULL: resource context is not enabled");return NULL;}
 snapshot=full_resource_context_snapshot(cpu,&hash);
 if(!snapshot){error_setg(errp,"SCUMM_FULL: resource context identity failed");return NULL;}
 QString *text=qstring_from_str(snapshot);GString *encoded=qobject_to_json(QOBJECT(text));
 char *result=g_strdup_printf("{\"schema\":\"fdisbull-scumm-full-resource-context-1\",\"catalog_sha256\":\"%s\",\"resource_context_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"state\":%s,\"canonical_state_json\":%s}",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,snapshot,encoded->str);
 g_string_free(encoded,true);qobject_unref(text);return result;
}
static char *get_full_resources(Object *obj, Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);
 if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.scheduler_enabled){error_setg(errp,"SCUMM_FULL: scheduler is not enabled");return NULL;}
 GString *json=g_string_new(NULL);g_autofree char *table_hash=full_resources_digest(cpu);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-resources-1\",\"catalog_sha256\":\"%s\",\"resource_table_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"resources\":[",cpu->full_catalog_sha256,table_hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(uint32_t n=0;n<cpu->full.resource_count;n++){
  ScummFullResource *r=&cpu->full.resources[n];
  g_string_append_printf(json,"%s{\"kind\":\"script\",\"id\":%u,\"size\":%u,\"sha256\":\"%s\",\"view_id\":%u,\"resident\":%s}",n?",":"",r->source.id,r->source.size,r->source.sha256,r->view_id,r->resident?"true":"false");
 }
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *get_full_pending(Object *obj,Error **errp)
{
 if(!stopped(obj,errp))return NULL;
 ScummCPU *cpu=SCUMM_CPU(obj);if(!cpu->env.full_mode){error_setg(errp,"SCUMM_FULL: profile is not enabled");return NULL;}
 ScummFullPending *p=&cpu->full.pending;
 if(!p->active)return g_strdup("{\"schema\":\"fdisbull-scumm-full-pending-1\",\"pending\":false}");
 const char *dialect=cpu->env.dialect==SCUMM_DIALECT_NES?"nes":cpu->env.dialect==SCUMM_DIALECT_C64?"c64":"classic";
 const ScummCodeView *view=scumm_view_get(&cpu->full_registry,p->view_id);
 if(!view){error_setg(errp,"SCUMM_FULL: pending view unavailable");return NULL;}
 return g_strdup_printf("{\"schema\":\"fdisbull-scumm-full-pending-1\",\"pending\":true,\"kind\":\"random_number\",\"id\":%" PRIu64 ",\"epoch\":%" PRIu64 ",\"version\":%u,\"dialect\":\"%s\",\"catalog_sha256\":\"%s\",\"view_id\":%u,\"resource_kind\":%u,\"resource_id\":%u,\"resource_sha256\":\"%s\",\"body_offset\":%u,\"body_size\":%u,\"code_sha256\":\"%s\",\"slot\":%u,\"slot_generation\":%" PRIu64 ",\"pc\":%u,\"next_pc\":%u,\"destination\":%u,\"max_signed\":%d,\"upper_bound\":%u,\"reply_queued\":%s}",p->id,p->epoch,cpu->env.version,dialect,cpu->full_catalog_sha256,p->view_id,view->resource->kind,view->resource->id,view->resource->sha256,view->body_offset,view->body_size,view->body_sha256,p->slot,p->slot_generation,p->pc,p->next_pc,p->destination,p->max_signed,p->upper_bound,p->reply_queued?"true":"false");
}
static void set_full_random_reply(Object *obj,const char *text,Error **errp)
{
 if(!stopped(obj,errp))return;
 ScummCPU *cpu=SCUMM_CPU(obj);ScummFullPending *p=&cpu->full.pending;
 if(!cpu->env.full_mode || cpu->env.state.status!=S_PENDING || !p->active){error_setg(errp,"SCUMM_FULL: no random request is pending");return;}
 if(!text || strlen(text)>1024){error_setg(errp,"SCUMM_FULL: invalid random reply");return;}
 Error *local=NULL;QObject *object=qobject_from_json(text,&local);
 if(!object){error_propagate(errp,local);return;}
 QDict *dict=qobject_to(QDict,object);uint64_t id,epoch,value;
 QNum *idnum=dict?qobject_to(QNum,qdict_get(dict,"id")):NULL;
 QNum *epochnum=dict?qobject_to(QNum,qdict_get(dict,"epoch")):NULL;
 QNum *valuenum=dict?qobject_to(QNum,qdict_get(dict,"value")):NULL;
 if(!dict || qdict_size(dict)!=3 || !idnum || !epochnum || !valuenum ||
    !qnum_get_try_uint(idnum,&id) || !qnum_get_try_uint(epochnum,&epoch) || !qnum_get_try_uint(valuenum,&value) ||
    id!=p->id || epoch!=p->epoch || p->reply_queued || value>UINT32_MAX || value>p->upper_bound){
  qobject_unref(object);error_setg(errp,"SCUMM_FULL: invalid, stale or duplicate random reply");return;
 }
 p->reply=(uint32_t)value;p->reply_queued=true;qobject_unref(object);
}
static char *full_actor_digest(const ScummCPU *cpu)
{
 bool wide=cpu->full.actor.snapshot_version==2;
 size_t size=wide?actor_snapshot_v2_size(&cpu->full.actor):full_actor_snapshot_size(&cpu->full.actor);
 g_autofree uint8_t *bytes=g_malloc(size);uint16_t costumes[256];
 for(size_t n=0;n<cpu->full.actor.state.actor_count;n++)costumes[n]=cpu->full.actor.state.actors[n].costume;
 if(!size || !(wide?actor_snapshot_v2_encode(&cpu->full.actor,costumes,cpu->full.actor.state.actor_count,bytes,size):full_actor_snapshot_encode(&cpu->full.actor,bytes,size)))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *full_actor_elevation_digest(const ScummCPU *cpu)
{
 const ActorElevationContext *c=cpu->full.elevation_context;if(!c)return NULL;
 size_t size=actor_elevation_snapshot_size(c->count);g_autofree uint8_t *bytes=g_malloc(size);
 if(!size||!actor_elevation_snapshot(c,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_elevation(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const ActorElevationContext *c=cpu->full.elevation_context;
 if(!cpu->env.full_mode||!c){error_setg(errp,"SCUMM_FULL: actor elevation unavailable");return NULL;}
 g_autofree char *hash=full_actor_elevation_digest(cpu);g_autofree char *actor_hash=full_actor_digest(cpu);
 if(!hash||!actor_hash){error_setg(errp,"SCUMM_FULL: actor elevation snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-actor-elevation-1\",\"catalog_sha256\":\"%s\",\"actor_elevation_sha256\":\"%s\",\"actor_state_sha256\":\"%s\",\"actor_elevation_epoch\":%" PRIu64 ",\"actor_elevation_generation\":%" PRIu64 ",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"values\":[",cpu->full_catalog_sha256,hash,actor_hash,c->epoch,c->generation,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<c->count;n++)g_string_append_printf(j,"%s%d",n?",":"",c->current[n]);
 g_string_append(j,"]}");return g_string_free(j,false);
}
static char *full_room_owned_digest(const ScummCPU *cpu)
{
 const RoomOwnedContext *c=cpu->full.room_owned_context;if(!c)return NULL;
 uint8_t bytes[ROOM_OWNED_SNAPSHOT_V2_SIZE];size_t size=room_owned_snapshot_size(c);if(!size||!room_owned_snapshot_encode_versioned(c,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_room_owned(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 const RoomOwnedContext *c=cpu->full.room_owned_context;
 if(!cpu->env.full_mode||!c||!cpu->full.actor_enabled){error_setg(errp,"SCUMM_FULL: room owned context unavailable");return NULL;}
 g_autofree char *hash=full_room_owned_digest(cpu);g_autofree char *actor_hash=full_actor_digest(cpu);
 if(!hash||!actor_hash){error_setg(errp,"SCUMM_FULL: room owned snapshot failed");return NULL;}
 const RoomOwnedState *r=&c->current;GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-room-owned-%u\",\"catalog_sha256\":\"%s\",\"room_owned_sha256\":\"%s\",\"actor_state_sha256\":\"%s\",\"room_owned_epoch\":%" PRIu64 ",\"room_owned_generation\":%" PRIu64 ",\"room_owned_actor_room_generation\":%" PRIu64 ",\"current_room\":%u,\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"state\":{",c->profile==2?2:1,cpu->full_catalog_sha256,hash,actor_hash,c->epoch,c->generation,cpu->full.actor.state.room_generation,cpu->full.actor.state.current_room,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 g_string_append_printf(j,"\"room_resource\":%d,\"room_object_count\":%d,\"palette_dirty_min\":%d,\"palette_dirty_max\":%d,\"palette_changed_counter\":%d,\"entry_offset\":%u,\"exit_offset\":%u,\"full_redraw\":%u,\"screen_effect_flag\":%u,\"new_effect\":%u,\"switch_effect\":%u,\"switch_effect2\":%u,\"shadow_present\":%u",r->room_resource,r->room_object_count,r->palette_dirty_min,r->palette_dirty_max,r->palette_changed_counter,r->entry_offset,r->exit_offset,r->full_redraw,r->screen_effect_flag,r->new_effect,r->switch_effect,r->switch_effect2,r->shadow_present);
 if(c->profile==2)g_string_append_printf(j,",\"do_effect\":%u",r->do_effect);
 g_string_append(j,",\"room_palette\":[");for(unsigned n=0;n<256;n++)g_string_append_printf(j,"%s%u",n?",":"",r->room_palette[n]);
 g_string_append(j,"],\"shadow_palette\":[");for(unsigned n=0;n<256;n++)g_string_append_printf(j,"%s%u",n?",":"",r->shadow_palette[n]);
 g_string_append(j,"],\"main_top\":[");for(unsigned n=0;n<ROOM_MAIN_DIRTY_COUNT;n++)g_string_append_printf(j,"%s%u",n?",":"",r->main_top[n]);
 g_string_append(j,"],\"main_bottom\":[");for(unsigned n=0;n<ROOM_MAIN_DIRTY_COUNT;n++)g_string_append_printf(j,"%s%u",n?",":"",r->main_bottom[n]);
 g_string_append(j,"]}}");return g_string_free(j,false);
}
static char *get_full_room_continuation(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode){error_setg(errp,"SCUMM_FULL: profile is not enabled");return NULL;}
 const RoomContinuation *c=&cpu->full.room_continuation;
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-room-continuation-1\",\"active\":%s,\"epoch\":%" PRIu64 ",\"next_id\":%" PRIu64 ",\"phase\":\"%s\",\"checkpoint\":{\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"slot\":%u,\"status\":%u}",
  c->active?"true":"false",c->epoch,c->next_id,
  !c->active?"none":c->phase==ROOM_CONT_EXIT?"after_start":"pending",
  cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,
  cpu->env.state.pc,cpu->env.view_id,cpu->active_slot,cpu->env.state.status);
 if(c->active){
  const RoomContinuationIdentity *p=&c->parent;
  g_string_append_printf(j,",\"operation\":{\"epoch\":%" PRIu64 ",\"id\":%" PRIu64 ",\"source_view_id\":%u,\"source_kind\":%u,\"slot\":%u,\"slot_generation\":%" PRIu64 ",\"script_id\":%u,\"pc\":%u,\"next_pc\":%u,\"opcode\":%u,\"code_sha256\":\"%s\",\"resource_kind\":%u,\"resource_id\":%u,\"resource_sha256\":\"%s\",\"catalog_sha256\":\"%s\",\"target\":%d,\"parent_retired\":%" PRIu64 "}",
   p->epoch,p->id,p->parent_view,p->source_kind,p->parent_slot,p->parent_generation,
   p->parent_script,p->parent_pc,p->parent_next,p->opcode,p->body_sha256,
   p->resource_kind,p->resource_id,p->resource_sha256,p->catalog_sha256,
   p->target,p->parent_retired);
 }
 g_string_append_c(j,'}');return g_string_free(j,false);
}
static char *full_actor_palette_digest(const ScummCPU *cpu)
{
 size_t count=cpu->full.actor.state.actor_count,size=actor_palette_snapshot_size(count);
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!cpu->full.actor_palette || !actor_palette_snapshot_encode(cpu->full.actor_palette,count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *full_actor_names_digest(const ScummCPU *cpu)
{
 size_t count=cpu->full.actor.state.actor_count,size=actor_name_snapshot_size(count);
 g_autofree uint8_t *bytes=g_malloc(size);
 if(!cpu->full.actor_names || !actor_name_snapshot_encode(cpu->full.actor_names,count,bytes,size))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
}
static char *get_full_actor_names(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.actor_names){error_setg(errp,"SCUMM_FULL: actor names unavailable");return NULL;}
 g_autofree char *hash=full_actor_names_digest(cpu);GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-names-1\",\"catalog_sha256\":\"%s\",\"actor_names_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"names\":[",cpu->full_catalog_sha256,hash,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<cpu->full.actor.state.actor_count;n++){
  const ActorNameEntry *entry=&cpu->full.actor_names[n];g_string_append_printf(json,"%s{\"id\":%zu,\"present\":%s,\"source\":",n?",":"",n,entry->present?"true":"false");
  if(entry->present){const ActorNameSource *source=&entry->source;g_string_append_printf(json,"{\"view_id\":%u,\"resource_kind\":%u,\"resource_id\":%u,\"resource_sha256\":\"%s\",\"body_offset\":%u,\"body_size\":%u,\"code_sha256\":\"%s\"}",source->view_id,source->resource_kind,source->resource_id,source->resource_sha256,source->body_offset,source->body_size,source->code_sha256);}
  else g_string_append(json,"null");
  g_string_append_printf(json,",\"instruction_pc\":%u,\"start\":%u,\"size\":%u}",entry->instruction_pc,entry->start,entry->size);
 }
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *get_full_actor_palette(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.actor_palette){error_setg(errp,"SCUMM_FULL: actor palette unavailable");return NULL;}
 g_autofree char *hash=full_actor_palette_digest(cpu);GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actor-palette-1\",\"catalog_sha256\":\"%s\",\"actor_palette_sha256\":\"%s\",\"actor_count\":%zu,\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"values\":[",cpu->full_catalog_sha256,hash,cpu->full.actor.state.actor_count,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id);
 for(size_t n=0;n<cpu->full.actor_palette_count;n++)g_string_append_printf(json,"%s%u",n?",":"",cpu->full.actor_palette[n]);
 g_string_append(json,"]}");return g_string_free(json,false);
}
static char *get_full_actors(Object *obj,Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj);if(!stopped(obj,errp))return NULL;
 if(!cpu->env.full_mode || !cpu->full.actor_enabled){error_setg(errp,"SCUMM_FULL: actor context unavailable");return NULL;}
 const ActorLogicState *state=&cpu->full.actor.state;g_autofree char *hash=full_actor_digest(cpu);
 const char *dialect=cpu->env.dialect==SCUMM_DIALECT_NES?"nes":cpu->env.dialect==SCUMM_DIALECT_C64?"c64":"classic";
 GString *json=g_string_new(NULL);
 g_string_append_printf(json,"{\"schema\":\"fdisbull-scumm-full-actors-%u\",\"catalog_sha256\":\"%s\",\"actor_state_sha256\":\"%s\",\"version\":%u,\"dialect\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"room_known\":%s,\"current_room\":%u,\"ego_known\":%s,\"ego_actor\":%u,\"default_talk_color\":%u,\"ego_positioned\":%s,\"actors\":[",cpu->full.actor.snapshot_version,cpu->full_catalog_sha256,hash,cpu->env.version,dialect,cpu->trace->epoch,cpu->trace->control_generation,cpu->env.state.retired,cpu->env.state.pc,cpu->env.view_id,state->room_context_known?"true":"false",state->current_room,state->ego_context_known?"true":"false",state->ego_actor,state->default_talk_color,state->ego_positioned?"true":"false");
 for(size_t n=0;n<state->actor_count;n++){
  const ActorLogicActor *a=&state->actors[n];
  g_string_append_printf(json,"%s{\"id\":%zu,\"sound\":%u,\"talk_color\":%u,\"speaking\":%u,\"anim_repeat\":%d,\"x\":%d,\"y\":%d,\"facing\":%u,\"target_facing\":%u,\"room\":%u,\"moving\":%u,\"costume\":%u,\"visible\":%s,\"ignore_turns\":%s,\"need_redraw\":%s,\"generation\":%" PRIu64 ",\"walkbox\":%u,\"walk_dest_box\":%u,\"walk_current_box\":%u,\"walk_dest_x\":%d,\"walk_dest_y\":%d,\"walk_dest_dir\":%d,\"walk_point3_x\":%d}",n?",":"",n,a->sound,a->talk_color,a->speaking,a->anim_repeat,a->x,a->y,a->facing,a->target_facing,a->room,a->moving,a->costume,a->visible?"true":"false",a->ignore_turns?"true":"false",a->need_redraw?"true":"false",a->generation,a->walkbox,a->walk_dest_box,a->walk_current_box,a->walk_dest_x,a->walk_dest_y,a->walk_dest_dir,a->walk_point3_x);
 }
 if(cpu->full.actor_ego_var>=0)g_string_append_printf(json,"],\"ego_var\":%d,\"ego_var_value\":%d}",cpu->full.actor_ego_var,cpu->full.vars[cpu->full.actor_ego_var]);
 else g_string_append(json,"]}");return g_string_free(json,false);
}
static char *get_full_objects(Object *obj,Error **errp)
{
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);
 if(!c->env.full_mode){error_setg(errp,"SCUMM_FULL: profile is not enabled");return NULL;}
 GString *j=g_string_new(NULL);g_autofree char *object_hash=full_objects_digest(c);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-objects-1\",\"catalog_sha256\":\"%s\",\"object_table_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"count\":%zu,\"objects\":[",c->full_catalog_sha256,object_hash,c->trace->epoch,c->trace->control_generation,c->env.state.retired,c->env.state.pc,c->env.view_id,c->full.object_tables.count);
 for(size_t i=0;i<c->full.object_tables.count;i++)g_string_append_printf(j,"%s{\"id\":%zu,\"kind\":\"foreground\",\"owner\":%u,\"state\":%u}",i?",":"",i,c->full.object_tables.owner[i],c->full.object_tables.state[i]);
 g_string_append(j,"]}");return g_string_free(j,false);
}
static char *v0_bits_digest(const ScummCPU *cpu)
{
 const V0BitsContext *b=cpu->full.v0_bits_context;if(!b)return NULL;
 uint8_t bytes[V0_BITS_SNAPSHOT_SIZE];if(!v0_bits_snapshot_encode(b,bytes,sizeof bytes))return NULL;
 return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_v0_bits(Object *obj,Error **errp)
{
 if(!stopped(obj,errp))return NULL;ScummCPU *c=SCUMM_CPU(obj);const V0BitsContext *b=c->full.v0_bits_context;
 if(!c->env.full_mode||!b){error_setg(errp,"SCUMM_FULL: v0 bitvars context unavailable");return NULL;}
 g_autofree char *hash=v0_bits_digest(c);if(!hash){error_setg(errp,"SCUMM_FULL: v0 bitvars snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-v0-bitvars-1\",\"version\":0,\"dialect\":\"classic\",\"catalog_sha256\":\"%s\",\"bitvars_sha256\":\"%s\",\"bitvars_epoch\":%" PRIu64 ",\"bitvars_generation\":%" PRIu64 ",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"values\":[",c->full_catalog_sha256,hash,b->epoch,b->generation,c->trace->epoch,c->trace->control_generation,c->env.state.retired,c->env.state.pc,c->env.view_id);
 for(unsigned n=0;n<V0_BITS_BYTES;n++)g_string_append_printf(j,"%s%u",n?",":"",b->current[n]);g_string_append(j,"]}");return g_string_free(j,false);
}
static char *verb_snapshot_hash(const ScummCPU *cpu,bool complement)
{
 if(complement){uint8_t bytes[VERB_COMPLEMENT_SNAPSHOT_SIZE];if(!cpu->full.verb_complement || !verb_complement_snapshot(cpu->full.verb_complement,bytes,sizeof bytes))return NULL;return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);}
 uint8_t bytes[VERB_AUTHORITY_SNAPSHOT_SIZE];if(!cpu->full.verb_authority || !verb_authority_snapshot(cpu->full.verb_authority,bytes,sizeof bytes))return NULL;return g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,sizeof bytes);
}
static char *get_full_verbs(Object *obj,Error **errp)
{
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);VerbAuthority *a=c->full.verb_authority;VerbComplement *v=c->full.verb_complement;
 if(!c->env.full_mode || !a || !v){error_setg(errp,"SCUMM_FULL: verb authority is unavailable");return NULL;}
 g_autofree char *table=verb_snapshot_hash(c,false),*extra=verb_snapshot_hash(c,true);
 if(!table||!extra){error_setg(errp,"SCUMM_FULL: verb snapshot failed");return NULL;}
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-verbs-1\",\"version\":%u,\"dialect\":\"classic\",\"catalog_sha256\":\"%s\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"verb_table_sha256\":\"%s\",\"verb_complement_sha256\":\"%s\",\"verb_table_epoch\":%" PRIu64 ",\"verb_table_generation\":%" PRIu64 ",\"verb_complement_epoch\":%" PRIu64 ",\"verb_complement_generation\":%" PRIu64 ",\"verb_ui_revision\":%" PRIu64 ",\"verb_user_state\":%u,\"verb_mouse_over\":%u,\"rows\":[",c->env.version,c->full_catalog_sha256,c->trace->epoch,c->trace->control_generation,c->env.state.retired,c->env.state.pc,c->env.view_id,table,extra,a->epoch,a->generation,v->epoch,v->generation,c->runtime.ui_revision,c->runtime.user_state,v->verb_mouse_over);
 for(unsigned i=0;i<SCUMM_VERBS;i++){
  const ScummVerb *b=&c->runtime.verbs[i];const ScummVerbNameSource *n=&a->provenance->names[i];
  g_string_append_printf(j,"%s{\"slot\":%u,\"id\":%u,\"x\":%u,\"y\":%u,\"saveid\":%u,\"imgindex\":%u,\"color\":%u,\"hicolor\":%u,\"dimcolor\":%u,\"type\":%u,\"charset\":%u,\"mode\":%u,\"key\":%u,\"center\":%u,\"prep\":%u,\"name_pc\":%u,\"name_size\":%u,\"source\":",i?",":"",i,b->id,b->x,b->y,b->saveid,b->imgindex,b->color,b->hicolor,b->dimcolor,b->type,b->charset,b->mode,b->key,b->center,b->prep,b->name_pc,b->name_size);
  if(!n->valid)g_string_append(j,"null}");else{const ScummCodeView *w=scumm_view_get(&c->full_registry,n->view_id);if(!w||!w->resource){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: missing verb source view");return NULL;}g_string_append_printf(j,"{\"view_id\":%u,\"slot_generation\":%" PRIu64 ",\"code_sha256\":\"%s\",\"resource_kind\":%u,\"resource_id\":%u,\"resource_sha256\":\"%s\",\"body_offset\":%u,\"body_size\":%u}}",n->view_id,n->slot_generation,n->code_sha256,w->resource->kind,w->resource->id,w->resource->sha256,w->body_offset,w->body_size);}
 }
 g_string_append(j,"],\"complement\":[");
 for(unsigned i=0;i<SCUMM_VERBS;i++){const VerbComplementSlot *x=&v->current[i];g_string_append_printf(j,"%s{\"slot\":%u,\"cur_right\":%d,\"cur_bottom\":%d,\"old_left\":%d,\"old_top\":%d,\"old_right\":%d,\"old_bottom\":%d,\"orig_left\":%d,\"background_color\":%u}",i?",":"",i,x->cur_right,x->cur_bottom,x->old_left,x->old_top,x->old_right,x->old_bottom,x->orig_left,x->background_color);}
 g_string_append(j,"]}");return g_string_free(j,false);
}
static char *get_full_state(Object *obj,Error **errp)
{
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);ScummState *s=&c->env.state;
 if(!c->env.full_mode){error_setg(errp,"SCUMM_FULL: profile is not enabled");return NULL;}
 const char *dialect=c->env.dialect==SCUMM_DIALECT_NES?"nes":c->env.dialect==SCUMM_DIALECT_C64?"c64":"classic";
 GString *j=g_string_new(NULL);g_autofree char *object_hash=full_objects_digest(c);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-state-1\",\"version\":%u,\"dialect\":\"%s\",\"catalog_sha256\":\"%s\",\"object_table_sha256\":\"%s\",\"sha256\":\"%s\",\"code_sha256\":\"%s\",\"size\":%u,\"view_id\":%u,\"variable_count\":%u,\"cutscene_exit_key\":%d,\"pc\":%u,\"status\":%u,\"fault\":%u,\"fault_opcode\":%u,\"retired\":%" PRIu64 ",\"run_retired\":%" PRIu64 ",\"mask\":%u,\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"vars\":[",c->env.version,dialect,c->full_catalog_sha256,object_hash,c->full_resource.sha256,c->full_resource.sha256,c->full_resource.size,c->env.view_id,c->full.variable_count,c->full.cutscene_exit_key,s->pc,s->status,s->fault,s->fault_opcode,s->retired,c->env.run_retired,c->env.mask,c->trace->epoch,c->trace->control_generation);
 for(unsigned n=0;n<c->full.variable_count;n++)g_string_append_printf(j,"%s%d",n?",":"",c->full.vars[n]);
 const char *reason=c->full.room_exec_blocked?"room_executable_view_required":c->full.box_flags_blocked_reason==2?"box_flags_range_required":c->full.box_flags_blocked_reason==1?"box_flags_context_required":c->full.v0_bits_blocked_reason==2?"v0_bitvars_shift_profile_required":c->full.v0_bits_blocked_reason==1?"v0_bitvars_context_required":c->full.verb_blocked_reason==5?"verb_create_required":c->full.verb_blocked_reason==4?"verb_name_source_required":c->full.verb_blocked_reason==3?"verb_hover_required":c->full.verb_blocked_reason==2?"verb_draw_required":c->full.verb_blocked_reason==1?"verb_context_required":c->full.room_load_blocked_reason==5?"room_transition_parent_required":c->full.room_load_blocked_reason==4?"room_load_profile_required":c->full.room_load_blocked_reason==3?"room_transition_required":c->full.room_load_blocked_reason==2?"room_load_context_required":c->full.room_load_blocked_reason==1?"room_load_actor_context_required":c->full.room_color_blocked_reason==3?"room_color_profile_required":c->full.room_color_blocked_reason==2?"room_color_palette_index_required":c->full.room_color_blocked_reason==1?"room_color_context_required":c->full.intrinsic_blocked_reason==2?"object_intrinsic_profile_required":c->full.intrinsic_blocked_reason==1?"object_intrinsic_context_required":c->full.owner_query_blocked_reason==1?"object_command_object_required":c->full.owner_query_blocked_reason==2?"object_owner_table_required":c->full.owner_query_blocked_reason==3?"object_owner_profile_required":c->full.text_blocked_reason==10?"text_name_context_required":c->full.text_blocked_reason==9?"text_variable_context_required":c->full.position_blocked_reason==3?"object_position_profile_required":c->full.position_blocked_reason==2?"object_position_room_context_required":c->full.position_blocked_reason==1?"object_position_context_required":c->full.text_blocked_reason==8?"text_layout_required":c->full.text_blocked_reason==7?"text_background_required":c->full.text_blocked_reason==6?"text_speech_required":c->full.text_blocked_reason==5?"text_control_required":c->full.text_blocked_reason==4?"text_narrator_required":c->full.text_blocked_reason==3?"text_in_room_talk_required":c->full.text_blocked_reason==2?"text_actor_context_required":c->full.text_blocked_reason==1?"text_profile_required":c->full.camera_blocked_reason==2?"camera_room_transition_required":c->full.camera_blocked_reason==3?"camera_ui_required":c->full.camera_blocked_reason?"camera_context_required":c->full.audio_blocked_reason?"audio_context_required":c->full.object_blocked_reason==2?"object_hook_required":c->full.object_blocked_reason?"object_context_required":c->full.actor_blocked_reason==1?"actor_query_object_context_required":c->full.actor_blocked_reason==2?"actor_query_context_required":c->full.actor_blocked_reason==3?"actor_palette_context_required":c->full.actor_blocked_reason==4?"actor_dependency_required":c->full.actor_blocked_reason==5?"actor_elevation_context_required":"none";
 g_string_append_printf(j,"],\"blocked_reason\":\"%s\",\"pending_actor_needs\":%u,\"pending_object_needs\":%u,\"required_object_hooks\":%u,\"pending_camera_needs\":%u,\"pending_position_needs\":%u,\"pending_intrinsic_needs\":%u",reason,c->full.actor_pending_needs,c->full.object_pending_needs,c->full.object_required_hooks,c->full.camera_pending_needs,c->full.position_pending_needs,c->full.intrinsic_pending_needs);
 if(c->full.scheduler_enabled){
  const ScummCodeView *view=scumm_view_get(&c->full_registry,c->env.view_id);
  g_autofree char *table_hash=full_resources_digest(c);
  g_string_append_printf(j,",\"resource_table_sha256\":\"%s\",\"active_code_sha256\":\"%s\",\"active_size\":%u,\"active_script_id\":%u,\"active_slot\":%u,\"active_generation\":%" PRIu64 ",\"clock_epoch\":%" PRIu64 ",\"last_clock_id\":%" PRIu64 "}",table_hash,view->body_sha256,view->body_size,c->env.active_script,c->active_slot,c->scheduler->slots[c->active_slot].starts,c->full.clock_epoch,c->full.last_clock_id);
  if(c->full.actor_enabled){g_autofree char *actor_hash=full_actor_digest(c);g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_state_sha256\":\"%s\"}",actor_hash);}
 }else if(c->full.actor_enabled){
  g_autofree char *actor_hash=full_actor_digest(c);
  g_string_append_printf(j,",\"actor_state_sha256\":\"%s\"}",actor_hash);
 }else g_string_append_c(j,'}');
 if(c->full.actor_palette){g_autofree char *palette_hash=full_actor_palette_digest(c);g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_palette_sha256\":\"%s\"}",palette_hash);}
 if(c->full.actor_names){g_autofree char *names_hash=full_actor_names_digest(c);g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_names_sha256\":\"%s\"}",names_hash);}
 if(c->full.camera_context){g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"last_camera_frame_id\":%" PRIu64 ",\"camera_target_room\":%d}",c->full.last_camera_frame_id,c->full.camera_target_room);}
 if(c->full.text_context){g_autofree char *hash=full_text_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: text snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"text_sha256\":\"%s\",\"text_epoch\":%" PRIu64 ",\"text_generation\":%" PRIu64 "}",hash,c->full.text_context->current.epoch,c->full.text_context->current.generation);}
 if(c->full.dialog_context){g_autofree char *hash=full_dialog_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: dialog snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"dialog_sha256\":\"%s\",\"dialog_epoch\":%" PRIu64 ",\"dialog_message_generation\":%" PRIu64 ",\"dialog_ui_generation\":%" PRIu64 "}",hash,c->full.dialog_context->epoch,c->full.dialog_context->message.generation,c->full.dialog_context->ui.generation);}
 if(c->full.audio_talk_enabled){g_autofree char *hash=full_audio_talk_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: audio talk snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"audio_talk_sha256\":\"%s\",\"audio_talk_epoch\":%" PRIu64 ",\"audio_talk_generation\":%" PRIu64 "}",hash,c->full.audio_talk.epoch,c->full.audio_talk.generation);}
 if(c->full.ui_context){g_autofree char *hash=full_ui_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: UI snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"ui_sha256\":\"%s\",\"ui_epoch\":%" PRIu64 ",\"ui_generation\":%" PRIu64 "}",hash,c->full.ui_context->ui.epoch,c->full.ui_context->ui.generation);}
 if(c->full.camera_context){g_autofree char *hash=full_camera_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: camera snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"camera_sha256\":\"%s\",\"camera_epoch\":%" PRIu64 "}",hash,c->full.camera_context->reset_epoch);}
 if(c->full.audio_context){g_autofree char *hash=full_audio_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: audio snapshot failed");return NULL;}const AudioLogicState *a=&c->full.audio_context->current;g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"audio_state_sha256\":\"%s\",\"audio_epoch\":%" PRIu64 ",\"audio_generation\":%" PRIu64 ",\"audio_last_operation\":%" PRIu64 ",\"audio_status\":%u,\"audio_gate\":%u}",hash,a->reset_epoch,a->generation,a->last_operation,c->full.audio_status,c->full.audio_gate);}
 if(c->full.room_stop_preflight){g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"room_stop_preflight\":%u}",c->full.room_stop_preflight);}
 if(c->full.room_load_target_known){g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"room_load_target\":%d,\"room_load_target_known\":true}",c->full.room_load_target);}
 if(c->full.v0_bits_context){g_autofree char *hash=v0_bits_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: v0 bitvars snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"bitvars_sha256\":\"%s\",\"bitvars_epoch\":%" PRIu64 ",\"bitvars_generation\":%" PRIu64 "}",hash,c->full.v0_bits_context->epoch,c->full.v0_bits_context->generation);}
 if(c->full.verb_authority){g_autofree char *table=verb_snapshot_hash(c,false),*extra=verb_snapshot_hash(c,true);if(!table||!extra){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: verb snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"verb_table_sha256\":\"%s\",\"verb_complement_sha256\":\"%s\",\"verb_table_epoch\":%" PRIu64 ",\"verb_table_generation\":%" PRIu64 ",\"verb_complement_epoch\":%" PRIu64 ",\"verb_complement_generation\":%" PRIu64 ",\"verb_ui_revision\":%" PRIu64 ",\"verb_user_state\":%u}",table,extra,c->full.verb_authority->epoch,c->full.verb_authority->generation,c->full.verb_complement->epoch,c->full.verb_complement->generation,c->runtime.ui_revision,c->runtime.user_state);}
 if(c->full.room_owned_context){g_autofree char *hash=full_room_owned_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: room owned snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"room_owned_sha256\":\"%s\",\"room_owned_epoch\":%" PRIu64 ",\"room_owned_generation\":%" PRIu64 ",\"room_owned_actor_room_generation\":%" PRIu64 "}",hash,c->full.room_owned_context->epoch,c->full.room_owned_context->generation,c->full.actor.state.room_generation);}
 if(c->full.elevation_context){g_autofree char *hash=full_actor_elevation_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: actor elevation snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_elevation_sha256\":\"%s\",\"actor_elevation_epoch\":%" PRIu64 ",\"actor_elevation_generation\":%" PRIu64 "}",hash,c->full.elevation_context->epoch,c->full.elevation_context->generation);}
 if(c->full.object_context){g_autofree char *hash=full_object_context_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: object context snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"object_context_sha256\":\"%s\"}",hash);}
 if(c->full.v0_context){g_autofree char *hash=full_actor_v0_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: v0 actor snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_v0_sha256\":\"%s\"}",hash);}
 if(c->full.show_scale_context){g_autofree char *hash=full_actor_show_scale_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: actor show scale snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_show_scale_sha256\":\"%s\"}",hash);}
 if(c->full.presentation_context){g_autofree char *hash=full_actor_presentation_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: actor presentation snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_presentation_sha256\":\"%s\"}",hash);}
 if(c->full.geometry_context){g_autofree char *hash=full_actor_geometry_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: actor geometry snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_geometry_sha256\":\"%s\"}",hash);}
 if(c->full.costume_context){g_autofree char *hash=full_actor_costume_digest(c);if(!hash){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: actor costume snapshot failed");return NULL;}g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"actor_costume_state_sha256\":\"%s\",\"costume_status\":%u}",hash,c->full.costume_status);}
 if(c->full.resource_context_enabled){
  g_autofree char *hash=NULL,*snapshot=full_resource_context_snapshot(c,&hash);
  if(!snapshot){g_string_free(j,true);error_setg(errp,"SCUMM_FULL: resource context identity failed");return NULL;}
  g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"resource_context_sha256\":\"%s\"}",hash);
 }
 g_string_truncate(j,j->len-1);g_string_append_printf(j,",\"resource_status\":%u}",c->full.resource_status);
 return g_string_free(j,false);
}
static char *get_state(Object *obj,Error **errp)
{
 if(SCUMM_CPU(obj)->env.full_mode)return get_full_state(obj,errp);
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);ScummState *s=&c->env.state;GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-early-state-1\",\"version\":%u,"
  "\"sha256\":\"%s\",\"size\":%u,\"pc\":%u,\"status\":%u,\"fault\":%u,"
  "\"fault_opcode\":%u,\"retired\":%" PRIu64 ",\"run_retired\":%" PRIu64
  ",\"mask\":%u,\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64
  ",\"count\":%u,\"capacity\":%u,\"sequence\":%" PRIu64
  ",\"stored\":[%" PRIu64 ",%" PRIu64 "],\"helper_calls\":%" PRIu64
  ",\"eligible\":[%" PRIu64 ",%" PRIu64 "],\"dropped\":[%" PRIu64
  ",%" PRIu64 "],\"vars\":[",c->env.version,c->sha256,c->env.code_size,s->pc,
  s->status,s->fault,s->fault_opcode,s->retired,c->env.run_retired,c->env.mask,
  c->trace->epoch,c->trace->control_generation,c->trace->count,c->trace->capacity,
  c->trace->sequence,c->trace->stored[0],c->trace->stored[1],c->trace->helper_calls,
  c->trace->eligible[0],c->trace->eligible[1],c->trace->dropped[0],c->trace->dropped[1]);
 for(unsigned k=0;k<256;k++)g_string_append_printf(j,"%s%u",k?",":"",s->vars[k]);
 g_string_append(j,"],\"actor_placement_model\":[");
 for(unsigned k=0;k<SCUMM_ACTORS;k++)g_string_append_printf(j,"%s[%u,%u,%u,%u]",k?",":"",k,
  s->actors[k].bound,s->actors[k].x,s->actors[k].y);
 g_string_append_printf(j,"],\"default_talk_color\":%u,\"actor_metadata\":[",s->default_talk_color);
 for(unsigned k=0;k<SCUMM_ACTORS;k++){
  ScummActor *a=&s->actors[k];
  g_string_append_printf(j,"%s{\"actor\":%u,\"room\":%u,\"costume\":%u,\"sound\":%u,\"talk_color\":%u,\"name_pc\":%u,\"name_size\":%u,\"palette\":[",k?",":"",k,a->room,a->costume,a->sound,a->talk_color,a->name_pc,a->name_size);
  for(unsigned p=0;p<32;p++) {
   if(a->palette_known[p])g_string_append_printf(j,"%s%u",p?",":"",a->palette[p]);
   else g_string_append(j,p?",null":"null");
  }
  g_string_append(j,"]}");
 }
 g_string_append(j,"]}");return g_string_free(j,false);
}
static char *get_scene(Object *obj,Error **errp)
{
 if(SCUMM_CPU(obj)->env.full_mode){error_setg(errp,"SCUMM_FULL: legacy scene schema unavailable");return NULL;}
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);ScummState *s=&c->env.state;ScummControl control;
 GString *j=g_string_new(c->env.multiglobal ? "{\"schema\":\"fdisbull-scumm-multiglobal-scene-1\",\"source\":" : "{\"schema\":\"fdisbull-scumm-scene-1\",\"source\":");
 json_source(j,c);
 g_string_append_printf(j,",\"checkpoint\":{\"trace_epoch\":%" PRIu64
  ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64
  ",\"pc\":%u,\"status\":%u,\"fault\":%u,\"fault_opcode\":%u,\"blocked_reason\":\"%s\"},"
  "\"observation\":",c->trace->epoch,c->trace->control_generation,s->retired,s->pc,
  s->status,s->fault,s->fault_opcode,scumm_block_reason(c->runtime.blocked_reason));
 json_observation(j,c->trace);
 g_string_append(j,",\"actors\":[");
 for(unsigned id=0;id<SCUMM_ACTORS;id++){
  if(id)g_string_append_c(j,',');
  json_actor(j,c,&s->actors[id],id);
 }
 g_string_append(j,"],\"resources\":");json_resources(j,c);
 g_string_append(j,",\"verbs\":");json_verbs(j,c);
 scumm_control_snapshot(s,&c->runtime,&control);
 if(c->env.full_mode && c->full.camera_context)control.camera_mode=c->full.camera_context->current.mode;
 g_string_append(j,",\"control\":");json_control(j,&control,s);
 g_string_append_c(j,'}');return g_string_free(j,false);
}
static char *get_runtime(Object *obj,Error **errp)
{
 if(SCUMM_CPU(obj)->env.full_mode && SCUMM_CPU(obj)->full.verb_authority){error_setg(errp,"SCUMM_FULL: legacy runtime schema unavailable for view-backed verbs");return NULL;}
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);ScummRuntime *r=&c->runtime;
 const char *types[]={"costume","room","script","sound"};
 GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-v2-runtime-1\","
  "\"enabled\":%s,\"profile\":\"%s\",\"code_sha256\":\"%s\","
  "\"manifest_sha256\":\"%s\",\"source_receipt_sha256\":\"%s\","
  "\"script_id\":%u,\"blocked_reason\":\"%s\",",
  r->enabled?"true":"false",c->env.multiglobal?"amiga-v2-multiglobal":r->enabled?"amiga-v2-isolated":"none",
  c->env.multiglobal?scumm_script_hash(c,r->script_id):c->sha256,
  c->bank?c->bank->manifest_sha256:"",c->bank?c->bank->source_receipt_sha256:"",
  r->script_id,scumm_block_reason(r->blocked_reason));
 if(c->env.multiglobal)g_string_append_printf(j,"\"active_script_id\":%u,\"active_code_sha256\":\"%s\",",c->env.active_script,c->sha256);
 g_string_append(j,"\"counts\":{");
 for(unsigned type=0;type<SCUMM_RESOURCE_TYPES;type++)
  g_string_append_printf(j,"%s\"%s\":%u",type?",":"",types[type],r->counts[type]);
 g_string_append_printf(j,"},\"control\":{\"user_state\":%u,\"user_put\":%u,"
  "\"cursor_visible\":%u,\"current_room\":%u,\"camera_mode\":%u,"
  "\"cutscene_active\":%u,\"saved_user_state\":%u,\"saved_cursor\":%u,"
  "\"saved_room\":%u,\"saved_camera_mode\":%u,\"override_pc\":%u,"
  "\"override_script\":%u,\"sentence_count\":%u,\"ui_revision\":%" PRIu64 "},\"resources\":[",
  r->user_state,r->user_put,r->cursor_visible,r->current_room,(c->env.full_mode && c->full.camera_context)?c->full.camera_context->current.mode:r->camera_mode,
  r->cutscene_active,r->saved_user_state,r->saved_cursor,r->saved_room,
  r->saved_camera_mode,r->override_pc,r->override_script,r->sentence_count,r->ui_revision);
 bool comma=false;
 for(unsigned type=0;type<SCUMM_RESOURCE_TYPES;type++)
  for(unsigned id=0;id<r->counts[type];id++){
   ScummResource *e=&r->resources[type][id];
   if(!e->available&&!e->resident&&!e->locked)continue;
   g_string_append_printf(j,"%s{\"type\":\"%s\",\"id\":%u,\"size\":%u,"
    "\"available\":%s,\"resident\":%s,\"locked\":%s,\"sha256\":\"%s\"}",
    comma?",":"",types[type],id,e->size,e->available?"true":"false",
    e->resident?"true":"false",e->locked?"true":"false",c->bank?c->bank->sha256[type][id]:"");
   comma=true;
  }
 g_string_append(j,"],\"verbs\":");json_verbs(j,c);
 g_string_append_c(j,'}');return g_string_free(j,false);
}
static void json_args(GString *j,const ScummInsn *i)
{
 g_string_append_c(j,'[');
 for(unsigned k=0;k<i->count;k++)g_string_append_printf(j,"%s[%u,%u,%u]",k?",":"",
  i->arg[k].kind,i->arg[k].value,i->arg[k].width);
 g_string_append_c(j,']');
}
static void json_decoded(GString *j,const ScummInsn *i)
{
 g_string_append_printf(j,"{\"op\":\"%s\",\"next\":%u,\"branch\":%d,\"conditional\":%u,"
  "\"subop\":%u,\"payload_pc\":%u,\"payload_size\":%u,\"args\":",
  scumm_op_name(i->op),i->next,i->target,i->conditional,i->subop,i->payload_pc,i->payload_size);
 json_args(j,i);g_string_append_c(j,'}');
}
static char *get_decode(Object *obj,Error **errp)
{
 if(SCUMM_CPU(obj)->env.full_mode){error_setg(errp,"SCUMM_FULL: use source-decode-2");return NULL;}
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);uint32_t pc=c->decode_pc;
 const char *stop="end";GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-early-decode-1\",\"version\":%u,"
  "\"sha256\":\"%s\",\"source\":",c->env.version,c->sha256);
 json_source(j,c);
 g_string_append_printf(j,",\"start_pc\":%u,\"limit\":%u,\"records\":[",pc,c->decode_limit);
 for(unsigned n=0;n<c->decode_limit&&pc<c->env.code_size;n++){
  ScummInsn i;bool ok=scumm_decode(c->env.version,scumm_active_code(c),c->env.code_size,pc,&i);
  g_string_append_printf(j,"%s{\"pc\":%u,\"opcode\":%u,\"op\":\"%s\",\"fault\":%u,"
   "\"size\":%u,\"next\":%u,\"branch\":%d,\"conditional\":%u,\"subop\":%u,\"payload_pc\":%u,\"payload_size\":%u,\"args\":",
   n?",":"",i.pc,i.opcode,scumm_op_name(i.op),i.fault,i.size,i.next,i.target,i.conditional,i.subop,i.payload_pc,i.payload_size);
  json_args(j,&i);
  if(ok&&i.size){
   g_string_append(j,",\"bytes\":");json_bytes(j,scumm_active_code(c)+i.pc,i.size);
  }
  g_string_append_c(j,'}');
  /* Retain the legacy fault row, but never advance it as a successful extent. */
  if(!ok||!i.size){stop="decode_fault";break;}
  if(i.framing==S_FRAME_VALUE_DEPENDENT){stop="context_required";break;}
  pc=i.next;
  stop=pc==c->env.code_size?"end":"limit";
 }
 g_string_append_printf(j,"],\"next_pc\":%u,\"stop\":\"%s\"}",pc,stop);
 return g_string_free(j,false);
}

/* Independent stopped source selection never changes the executing slot. */
static void get_source_uint(Object *obj, Visitor *v, const char *name, void *opaque, Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj); unsigned field=(uintptr_t)opaque; uint64_t value;
 if(!stopped(obj,errp))return;
 value=field==0?cpu->source_kind:field==1?cpu->source_id:cpu->source_pc;
 visit_type_uint64(v,name,&value,errp);
}
static void get_full_view(Object *obj, Visitor *v, const char *name, void *opaque, Error **errp)
{
 ScummCPU *cpu = SCUMM_CPU(obj);
 uint64_t value = cpu->full_source_view;
 if (stopped(obj, errp)) visit_type_uint64(v, name, &value, errp);
}
static void set_full_view(Object *obj, Visitor *v, const char *name, void *opaque, Error **errp)
{
 ScummCPU *cpu = SCUMM_CPU(obj); uint64_t value;
 if (!visit_type_uint64(v, name, &value, errp) || !stopped(obj, errp)) return;
 if (!cpu->env.full_mode || value > SCUMM_VIEW_ID_MAX ||
     (value && !scumm_view_get(&cpu->full_registry, value))) {
  error_setg(errp, "SCUMM_SOURCE: view unavailable"); return;
 }
 cpu->full_source_view = value;
}
static void set_source_uint(Object *obj, Visitor *v, const char *name, void *opaque, Error **errp)
{
 ScummCPU *cpu=SCUMM_CPU(obj); unsigned field=(uintptr_t)opaque; uint64_t value;
 if(!visit_type_uint64(v,name,&value,errp)||!stopped(obj,errp))return;
 if((field==0&&value>2)||(field==1&&value>255)||(field==2&&value>SCUMM_CODE_MAX)){
  error_setg(errp,"SCUMM_CONTROL: invalid %s",name);return;
 }
 if(field==0)cpu->source_kind=value;else if(field==1)cpu->source_id=value;else cpu->source_pc=value;
}
static void source_edge(GString *j, const char *kind, int64_t pc, size_t size, bool comma)
{
 if(!strcmp(kind,"call"))g_string_append_printf(j,"%s{\"kind\":\"%s\",\"pc\":null,\"in_range\":null}",comma?",":"",kind);
 else g_string_append_printf(j,"%s{\"kind\":\"%s\",\"pc\":%" PRId64 ",\"in_range\":%s}",comma?",":"",kind,pc,pc>=0&&(uint64_t)pc<size?"true":"false");
}
static void source_target_edge(GString *j, const char *kind, const char *target_kind,
                               const ScummArg *arg, bool comma)
{
 g_string_append_printf(j,"%s{\"kind\":\"%s\",\"pc\":null,\"in_range\":null,\"target_kind\":\"%s\",\"target_id\":",comma?",":"",kind,target_kind);
 if(arg->kind==S_IMM)g_string_append_printf(j,"%u",arg->value);
 else g_string_append(j,"null");
 g_string_append_printf(j,",\"operand\":[%u,%u,%u]}",arg->kind,arg->value,arg->width);
}
/* Static domains describe possible effects; they do not claim retirement. */
static void source_effects(GString *j, const ScummInsn *insn,bool full_profile,unsigned version,unsigned dialect)
{
 const char *domain="unknown",*access="unknown";int subject=-1;bool object_write;
 if(full_profile && version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS){domain="geometry";access="write";subject=0;}
 else if(full_profile && version==0 && (insn->handler_id==SCUMM_HANDLER_O_SETBITVAR||insn->handler_id==SCUMM_HANDLER_O_GETBITVAR)){
  domain="bitvars";access=insn->handler_id==SCUMM_HANDLER_O_SETBITVAR?"write":"read";subject=insn->handler_id==SCUMM_HANDLER_O_SETBITVAR?0:1;
 }else if(full_profile && (insn->handler_id==SCUMM_HANDLER_O5_GETACTORCOSTUME || insn->handler_id==SCUMM_HANDLER_O5_GETACTORFACING ||
    insn->handler_id==SCUMM_HANDLER_O5_GETACTORMOVING || insn->handler_id==SCUMM_HANDLER_O_GETACTORMOVING ||
    insn->handler_id==SCUMM_HANDLER_O5_GETACTORROOM || insn->handler_id==SCUMM_HANDLER_O2_GETACTORELEVATION || insn->handler_id==SCUMM_HANDLER_O2_GETACTORWALKBOX ||
    insn->handler_id==SCUMM_HANDLER_O2_GETACTORX || insn->handler_id==SCUMM_HANDLER_O2_GETACTORY)){
  domain="actor";access="read";subject=1;
 }else if(full_profile && (insn->handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION || (insn->handler_id==SCUMM_HANDLER_O2_ACTOROPS && (insn->subop==1 || insn->subop==2 || insn->subop==3 || insn->subop==4 || insn->subop==5)) ||
    insn->handler_id==SCUMM_HANDLER_O2_WALKACTORTO || insn->handler_id==SCUMM_HANDLER_O2_PUTACTOR ||
    insn->handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR || insn->handler_id==SCUMM_HANDLER_O_ANIMATEACTOR)){
  domain="actor";access="write";subject=0;
 }else if(full_profile && scumm_full_is_text_handler(insn->handler_id)){
  domain="text";access="write";subject=insn->count?0:-1;
 }else if(full_profile && scumm_full_is_inventory_handler(insn->handler_id)){
  domain="object";access="write";subject=insn->count?0:-1;
 }else if(full_profile && version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O2_VERBOPS){
  domain="verb";access="write";subject=insn->count>1?1:-1;
 }else if(full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O5_LOADROOM){
  domain="room";access="write";subject=0;
 }else if(full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O2_ROOMOPS && insn->subop!=1){
  if(insn->subop==2){domain="room";access="write";}else{domain="none";access="none";}
 }else if(full_profile && scumm_full_is_camera_handler(insn)){
  domain="camera";access="write";subject=insn->count?0:-1;
 }else if(full_profile && scumm_full_is_audio_handler(insn->handler_id)){
  domain="audio";access=insn->handler_id==SCUMM_HANDLER_O5_ISSOUNDRUNNING?"read":"write";subject=insn->handler_id==SCUMM_HANDLER_O5_ISSOUNDRUNNING?1:insn->count?0:-1;
 }else if(full_profile && version>0 && (insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON || insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF)){
  domain="object";access="write";subject=0;
 }else if(full_profile && (insn->handler_id==SCUMM_HANDLER_O5_GETOBJECTOWNER || insn->handler_id==SCUMM_HANDLER_O_GETOBJECTOWNER)){
  domain="object";access="read";subject=1;
 }else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_IFCLASSOFIS){
  domain="object";access="read";subject=0;
 }else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_GETOBJPREPOSITION){
  domain="object";access="read";subject=1;
 }else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION){
  if(dialect==FULL_RESOURCE_NES){domain="none";access="none";}else{domain="object";access="write";subject=0;}
 }else if(full_profile && (scumm_full_resource_handler(0,insn->handler_id)||scumm_full_resource_handler(1,insn->handler_id))){
  if(scumm_full_resource_static_noop(insn)){domain="none";access="none";}
  else{domain="resource";access="write";if(insn->count)subject=0;}
 }else if(scumm_full_object_access(insn->handler_id,&object_write)){
  domain="object";access=object_write?"write":"read";if(insn->count)subject=0;
 }else switch(insn->op){
 case S_PLACE:case S_ACTOR_CONFIG:case S_ACTOR_ROOM:case S_ANIMATE:case S_WALK:
  domain="actor";subject=0;break;
 case S_GET_ACTOR_COSTUME:domain="actor";subject=1;break;
 case S_RESOURCE:domain="resource";subject=0;break;
 case S_LOAD_ROOM:domain="room";subject=0;break;
 case S_PRINT:domain="text";if(insn->count)subject=0;break;
 case S_VERB:domain="verb";subject=0;break;
 case S_CUTSCENE:case S_CURSOR:case S_LIGHTS:case S_OVERRIDE:domain="control";break;
 case S_START_SCRIPT:case S_STOP_SCRIPT:case S_CHAIN_SCRIPT:domain="script";subject=0;break;
 case S_STOP:case S_YIELD:domain="script";break;
 case S_JUMP:case S_EQ:case S_NE:case S_ZERO:case S_NONZERO:case S_GE:case S_LE:case S_LT:case S_GT:
  domain="control";break;
 case S_MOVE:case S_ADD:case S_SUB:case S_INC:case S_DEC:case S_RANGE:
 case S_MOVE_IND:case S_ADD_IND:case S_SUB_IND:case S_SET_BIT_VAR:case S_GET_BIT_VAR:
  domain="variable";break;
 case S_NOP:domain="none";if(full_profile)access="none";break;
 default:break;
 }
 bool costume_potential=full_profile && (insn->handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR || (version==0 && insn->handler_id==SCUMM_HANDLER_O_ANIMATEACTOR));
 bool geometry_potential=full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O2_WALKACTORTO;
 bool costume_set_potential=full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O2_ACTOROPS && insn->subop==4;
 if(full_profile && version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS)
  g_string_append(j,",\"effect_domains\":[\"geometry\",\"resource\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"geometry\",\"access\":\"read_write\",\"condition\":\"box_flags\",\"target_operand\":0},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"room_geometry\"}],\"subject_operand\":");
 else  if(full_profile && version==0 && insn->handler_id==SCUMM_HANDLER_O_SETBITVAR)
  g_string_append(j,",\"effect_domains\":[\"bitvars\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"bitvars\",\"access\":\"read_write\",\"condition\":\"v0_bit_byte\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && version==0 && insn->handler_id==SCUMM_HANDLER_O_GETBITVAR)
  g_string_append(j,",\"effect_domains\":[\"bitvars\",\"variable\"],\"effect_access\":\"read\",\"effect_details\":[{\"domain\":\"bitvars\",\"access\":\"read\",\"condition\":\"v0_bit_byte\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && scumm_full_is_text_handler(insn->handler_id))
  g_string_append_printf(j,",\"effect_domains\":[\"text\",\"actor\",\"ui\",\"audio\",\"variable\",\"script\",\"resource\"%s],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"text\",\"access\":\"write\",\"condition\":\"print_text\"},{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"actor_room\",\"target_operand\":%s},{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"in_room_actor_talk\",\"target_operand\":%s},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"talk_display_or_restore\"},{\"domain\":\"audio\",\"access\":\"write\",\"condition\":\"stop_talk_sound\"},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"talk_message_variables\"},%s{\"domain\":\"script\",\"access\":\"write\",\"condition\":\"actor_talk_script\"},{\"domain\":\"resource\",\"access\":\"read_write\",\"condition\":\"talk_animation_resource\"}],\"subject_operand\":",version>0?",\"verb\"":"",insn->count?"0":"null",insn->count?"0":"null",version>0?"{\"domain\":\"variable\",\"access\":\"read\",\"condition\":\"string_controls_4_5_6_7\"},{\"domain\":\"verb\",\"access\":\"read\",\"condition\":\"name_control_5\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"verb_name_source\"},{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"name_control_6\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"actor_name_source\"},":"");
 else if(full_profile && version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O2_VERBOPS){
  g_string_append_printf(j,",\"effect_domains\":[\"verb\",\"ui\"%s],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"verb\",\"access\":\"read_write\",\"condition\":\"verb_slot\",\"target_operand\":1},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"verb_redraw_hover\"}%s],\"subject_operand\":",insn->subop==255?"":",\"resource\"",insn->subop==255?"":",{\"domain\":\"resource\",\"access\":\"write\",\"condition\":\"verb_name_resource\",\"target_operand\":1}");
 }
 else if(full_profile && version>0 && (insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON || insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF))
  g_string_append(j,",\"effect_domains\":[\"object\",\"ui\",\"resource\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"read_write\",\"condition\":\"intrinsic_state\",\"target_operand\":0},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"object_dirty\",\"target_operand\":0},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"local_geometry\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_PICKUPOBJECT && dialect==FULL_RESOURCE_NES)
  g_string_append_printf(j,",\"effect_domains\":[\"object\",\"resource\",\"ui\",\"audio\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"write\",\"condition\":\"local_object_found\",\"target_operand\":0},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"inventory_copy\",\"target_operand\":0},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"pickup_redraw\"},{\"domain\":\"audio\",\"access\":\"write\",\"condition\":\"nes_pickup_sound\"}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_PICKUPOBJECT)
  g_string_append_printf(j,",\"effect_domains\":[\"object\",\"resource\",\"ui\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"write\",\"condition\":\"local_object_found\",\"target_operand\":0},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"inventory_copy\",\"target_operand\":0},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"pickup_redraw\"}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_SETOWNEROF)
  g_string_append_printf(j,",\"effect_domains\":[\"object\",\"ui\",\"resource\",\"script\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"write\",\"condition\":\"owner_set\",\"target_operand\":0},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"inventory_redraw\"},{\"domain\":\"resource\",\"access\":\"write\",\"condition\":\"owner_zero_cleanup\",\"target_operand\":0},{\"domain\":\"script\",\"access\":\"write\",\"condition\":\"owner_zero_stop_object_script\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O5_ACTORFOLLOWCAMERA)
  g_string_append_printf(j,",\"effect_domains\":[\"camera\",\"actor\",\"ui\",\"resource\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"camera\",\"access\":\"write\",\"condition\":\"actor_valid\"},{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"actor_valid\",\"target_operand\":0},{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"same_room_redraw\",\"target_operand\":null},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"inventory_script_ex\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"room_geometry\"}],\"subject_operand\":");
 else if(full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O5_LOADROOM)
  g_string_append(j,",\"effect_domains\":[\"room\",\"actor\",\"resource\",\"script\",\"ui\",\"audio\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"room\",\"access\":\"write\",\"condition\":\"load_room_redraw\",\"target_operand\":0},{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"current_room\"},{\"domain\":\"resource\",\"access\":\"read_write\",\"condition\":\"room_transition\",\"target_operand\":0},{\"domain\":\"script\",\"access\":\"write\",\"condition\":\"room_transition\"},{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"room_transition\"},{\"domain\":\"ui\",\"access\":\"write\",\"condition\":\"room_transition\"},{\"domain\":\"audio\",\"access\":\"write\",\"condition\":\"room_transition\"},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"room_transition\"}],\"subject_operand\":");
 else if(full_profile && version>0 && insn->handler_id==SCUMM_HANDLER_O2_ROOMOPS && insn->subop==2)
  g_string_append(j,",\"effect_domains\":[\"room\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"room\",\"access\":\"write\",\"condition\":\"room_palette\"}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_ROOMOPS && insn->subop==1)
  g_string_append_printf(j,",\"effect_domains\":[\"camera\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"camera\",\"access\":\"write\",\"condition\":\"camera_bounds\"},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"camera_bounds_bound\"}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O5_ISSOUNDRUNNING){
  bool zero=insn->count>1&&insn->arg[1].kind==S_IMM&&insn->arg[1].value==0;
  if(zero){subject=0;g_string_append(j,",\"effect_domains\":[\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");}
  else g_string_append(j,",\"effect_domains\":[\"audio\",\"resource\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"audio\",\"access\":\"read\",\"condition\":\"sound_nonzero\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"sound_lookup\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 }
 else if(full_profile && version>0 && (insn->handler_id==SCUMM_HANDLER_O5_STARTSOUND || insn->handler_id==SCUMM_HANDLER_O5_STARTMUSIC))
  g_string_append_printf(j,",\"effect_domains\":[\"audio\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"audio\",\"access\":\"write\",\"condition\":\"queue_admitted\"},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"audio_globals_bound\"}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_IFCLASSOFIS)
  g_string_append_printf(j,",\"effect_domains\":[\"object\",\"resource\"],\"effect_access\":\"read\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"read\",\"condition\":\"object_found\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"obcd_copy\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_GETOBJPREPOSITION)
  g_string_append(j,",\"effect_domains\":[\"object\",\"resource\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"read\",\"condition\":\"object_found\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"obcd_copy\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && (insn->handler_id==SCUMM_HANDLER_O5_GETOBJECTOWNER || insn->handler_id==SCUMM_HANDLER_O_GETOBJECTOWNER)){
  bool command=version==0 && insn->count>1 && (insn->arg[1].kind!=S_IMM || insn->arg[1].value==0);
  if(command)g_string_append(j,",\"effect_domains\":[\"object\",\"control\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"read\",\"condition\":\"object_owner\",\"target_operand\":1},{\"domain\":\"control\",\"access\":\"read\",\"condition\":\"zero_object_command_fallback\"},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
  else g_string_append(j,",\"effect_domains\":[\"object\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"read\",\"condition\":\"object_owner\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 }
 else if(full_profile && (insn->handler_id==SCUMM_HANDLER_O5_GETACTORCOSTUME || insn->handler_id==SCUMM_HANDLER_O5_GETACTORFACING || insn->handler_id==SCUMM_HANDLER_O5_GETACTORMOVING || insn->handler_id==SCUMM_HANDLER_O_GETACTORMOVING || insn->handler_id==SCUMM_HANDLER_O5_GETACTORROOM || insn->handler_id==SCUMM_HANDLER_O2_GETACTORELEVATION || insn->handler_id==SCUMM_HANDLER_O2_GETACTORWALKBOX))
  g_string_append(j,",\"effect_domains\":[\"actor\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"actor_query\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile && insn->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION && dialect!=FULL_RESOURCE_NES)
  g_string_append_printf(j,",\"effect_domains\":[\"object\",\"resource\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"object\",\"access\":\"write\",\"condition\":\"object_found\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"obcd_copy\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile&&version==0&&(insn->handler_id==SCUMM_HANDLER_O2_GETACTORX||insn->handler_id==SCUMM_HANDLER_O2_GETACTORY))
  g_string_append_printf(j,",\"effect_domains\":[\"actor\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"typed_actor_position\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 else if(full_profile&&version>0&&(insn->handler_id==SCUMM_HANDLER_O2_GETACTORX||insn->handler_id==SCUMM_HANDLER_O2_GETACTORY)){
  bool zero=insn->count>1&&insn->arg[1].kind==S_IMM&&insn->arg[1].value==0;
  if(zero){subject=0;g_string_append_printf(j,",\"effect_domains\":[\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");}
  else g_string_append_printf(j,",\"effect_domains\":[\"actor\",\"object\",\"resource\",\"variable\"],\"effect_access\":\"write\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"read\",\"condition\":\"actor_or_owner_position\",\"target_operand\":1},{\"domain\":\"object\",\"access\":\"read\",\"condition\":\"object_position\",\"target_operand\":1},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"object_obcd_position\",\"target_operand\":1},{\"domain\":\"variable\",\"access\":\"write\",\"condition\":\"query_result\",\"target_operand\":0}],\"subject_operand\":");
 }
 else if(costume_potential)
  g_string_append_printf(j,",\"effect_domains\":[\"actor\",\"resource\"],\"effect_access\":\"%s\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"actor_valid\"},{\"domain\":\"resource\",\"access\":\"read_write\",\"condition\":\"costume_decode\"}],\"subject_operand\":",access);
 else if(geometry_potential)
  g_string_append_printf(j,",\"effect_domains\":[\"actor\",\"resource\"],\"effect_access\":\"%s\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"actor_valid\"},{\"domain\":\"resource\",\"access\":\"read\",\"condition\":\"geometry_adjust\"}],\"subject_operand\":",access);
 else if(costume_set_potential)
  g_string_append_printf(j,",\"effect_domains\":[\"actor\",\"resource\"],\"effect_access\":\"%s\",\"effect_details\":[{\"domain\":\"actor\",\"access\":\"write\",\"condition\":\"actor_valid\"},{\"domain\":\"resource\",\"access\":\"read_write\",\"condition\":\"visible_costume_load\",\"target_operand\":1},{\"domain\":\"resource\",\"access\":\"read_write\",\"condition\":\"moving_old_costume\",\"target_operand\":null}],\"subject_operand\":",access);
 else g_string_append_printf(j,",\"effect_domains\":[\"%s\"],\"effect_access\":\"%s\",\"subject_operand\":",domain,access);
 if(subject<0||subject>=insn->count)g_string_append(j,"null");else g_string_append_printf(j,"%d",subject);
}
static char *source_decode(Object *obj, Error **errp,bool full_profile)
{
 if(!stopped(obj,errp))return NULL;
 ScummCPU *cpu=SCUMM_CPU(obj);
 if(cpu->env.full_mode!=full_profile){error_setg(errp,"SCUMM_SOURCE: selector schema/profile mismatch");return NULL;} const uint8_t *code; size_t size,offset=0;
 unsigned kind=cpu->source_kind,id=cpu->source_id,type=0; const char *label,*whole="";
 const ScummCodeView *selected_view=NULL;
 if (full_profile && kind) {error_setg(errp,"SCUMM_SOURCE: use scumm-full-source-view");return NULL;}
 if (full_profile) {
  uint32_t view_id = cpu->full_source_view ? cpu->full_source_view : cpu->env.view_id;
  const ScummCodeView *view = scumm_view_get(&cpu->full_registry, view_id);
  if (!view) { error_setg(errp, "SCUMM_SOURCE: view unavailable"); return NULL; }
  selected_view = view;
  code = view->resource->bytes + view->body_offset; size = view->body_size;
  offset = view->body_offset; label = "view"; id = view_id; whole = view->resource->sha256;
  kind = 0;
 } else if(!kind){
  code=scumm_active_code(cpu);size=cpu->env.code_size;label="active";
  if(cpu->env.multiglobal){id=cpu->env.active_script;kind=id>=256?2:1;if(kind==2)id-=256;}
  else if(full_profile){id=cpu->env.view_id;label="view";whole=cpu->sha256;}
 }else{
  if(!cpu->bank){error_setg(errp,"SCUMM_SOURCE: resource bank required");return NULL;}
  type=kind==1?S_RES_SCRIPT:S_RES_ROOM;
  if(id>=cpu->runtime.counts[type]||!cpu->runtime.resources[type][id].available){
   error_setg(errp,"SCUMM_SOURCE: resource unavailable");return NULL;
  }
  size=cpu->runtime.resources[type][id].size;code=cpu->bank->bytes[type][id];
  if(kind==1)offset=4;
  else{
   if(size<28){error_setg(errp,"SCUMM_SOURCE: truncated room header");return NULL;}
   offset=(unsigned)code[26]|((unsigned)code[27]<<8);
   if(offset<28){error_setg(errp,"SCUMM_SOURCE: room entry unavailable");return NULL;}
  }
  if(offset>=size){error_setg(errp,"SCUMM_SOURCE: empty or invalid body");return NULL;}
  code+=offset;size-=offset;label=kind==1?"global_script":"room_entry";
 }
 if(kind){
  type=kind==1?S_RES_SCRIPT:S_RES_ROOM;
  whole=cpu->bank->sha256[type][id];
  if(!offset)offset=kind==1?4:cpu->room_entry_offset[id];
  label=kind==1?"global_script":"room_entry";
 }
 if(cpu->source_pc>size){error_setg(errp,"SCUMM_SOURCE: PC outside body");return NULL;}
 g_autofree char *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,code,size);
 GString *j=g_string_new(NULL);uint32_t pc=cpu->source_pc;const char *stop="end";
 const char *dialect=cpu->env.dialect==SCUMM_DIALECT_NES?"nes":cpu->env.dialect==SCUMM_DIALECT_C64?"c64":"classic";
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-source-decode-%u\",\"version\":%u",full_profile?2:1,cpu->env.version);
 if(full_profile)g_string_append_printf(j,",\"dialect\":\"%s\"",dialect);
 g_string_append_printf(j,",\"source\":{\"kind\":\"%s\",\"id\":%u,\"resource_sha256\":\"%s\",\"body_offset\":%zu,\"body_size\":%zu,\"code_sha256\":\"%s\"",label,id,whole,offset,size,hash);
 if(selected_view)g_string_append_printf(j,",\"resource_kind\":%u,\"resource_id\":%u,\"entry_pc\":%u,\"object_id\":%u,\"entry_id\":%u",selected_view->resource->kind,selected_view->resource->id,selected_view->entry_pc,selected_view->object_id,selected_view->entry_id);
 g_string_append_printf(j,"},\"start_pc\":%u,\"records\":[",pc);
 for(unsigned n=0;n<cpu->decode_limit&&pc<size;n++){
  ScummInsn insn;bool ok=full_profile?scumm_decode_profile(cpu->env.version,cpu->env.dialect,code,size,pc,&insn):scumm_decode(cpu->env.version,code,size,pc,&insn);
  g_string_append_printf(j,"%s{\"pc\":%u,\"opcode\":%u,\"op\":\"%s\",\"handler_id\":%u,\"handler\":\"%s\",\"fault\":%u,\"size\":%u,\"next\":%u,\"framing\":\"%s\",\"args\":",n?",":"",insn.pc,insn.opcode,scumm_op_name(insn.op),insn.handler_id,scumm_handler_name(insn.handler_id),insn.fault,insn.size,insn.next,insn.framing==S_FRAME_VALUE_DEPENDENT?"value_dependent":"fixed");
  json_args(j,&insn);source_effects(j,&insn,full_profile,cpu->env.version,cpu->env.dialect);
  if(full_profile){
   FullHandlerDescriptor descriptor;
   g_string_append_printf(j,",\"execution_support\":\"%s\"",scumm_full_execution_support_profile(cpu->env.version,cpu->env.dialect,&insn,cpu->full.scheduler_enabled,cpu->full.actor_enabled,cpu->full.resource_context_enabled,cpu->full.object_context!=NULL,cpu->full.audio_context!=NULL,cpu->full.camera_context!=NULL,cpu->full.room_owned_context!=NULL,cpu->full.verb_authority!=NULL,cpu->full.v0_bits_context!=NULL,cpu->full.geometry_context!=NULL));
   if(full_handler_descriptor(cpu->env.version,cpu->env.dialect,insn.handler_id,insn.opcode,insn.subop,&descriptor)){
    g_string_append_printf(j,",\"handler_descriptor\":{\"qualification\":\"provisional\",\"classification\":%u,\"control_flow\":%u,\"read_domains\":%u,\"write_domains\":%u,\"implicit_effect_domains\":%u,\"capture_candidate_domains\":%u,\"context_dependencies\":%u,\"source_file\":\"%s\",\"source_line\":%u,\"source_body_sha256\":\"%s\",\"operands\":[",descriptor.classification,descriptor.control_flow,descriptor.read_domains,descriptor.write_domains,descriptor.implicit_effect_domains,descriptor.capture_candidate_domains,descriptor.context_dependencies,descriptor.source_file,descriptor.source_line,descriptor.source_body_sha256);
    for(unsigned role=0;role<descriptor.role_count;role++)g_string_append_printf(j,"%s{\"arg_index\":%u,\"role\":%u,\"access\":%u}",role?",":"",descriptor.roles[role].arg_index,descriptor.roles[role].role,descriptor.roles[role].access);
    g_string_append(j,"]}");
   }
  }
  if(ok&&insn.size){g_string_append(j,",\"bytes\":");json_bytes(j,code+insn.pc,insn.size);}
  if(insn.framing==S_FRAME_VALUE_DEPENDENT){
   g_string_append(j,",\"selector_operand\":0,\"frame_alternatives\":[");
   for(unsigned a=0;a<insn.alt_count;a++){
    ScummFrameAlt *f=&insn.alt[a];
    g_string_append_printf(j,"%s{\"condition\":\"%s\",\"size\":%u,\"next\":%u,\"fault\":%u,\"in_range\":%s",a?",":"",f->condition==S_FRAME_SELECTOR_FC_OR_FB?"selector_is_fc_or_fb":"selector_other",f->size,f->next,f->fault,f->next<size?"true":"false");
    if(f->size<=size-insn.pc){g_string_append(j,",\"bytes\":");json_bytes(j,code+insn.pc,f->size);}
    g_string_append_c(j,'}');
   }
   g_string_append_c(j,']');
  }
  g_string_append(j,",\"successors\":[");
  if(ok&&insn.size){
   if(insn.framing==S_FRAME_VALUE_DEPENDENT){
    for(unsigned a=0;a<insn.alt_count;a++){
     ScummFrameAlt *f=&insn.alt[a];
     g_string_append_printf(j,"%s{\"kind\":\"frame_alternative\",\"condition\":\"%s\",\"pc\":%u,\"fault\":%u,\"in_range\":%s}",a?",":"",f->condition==S_FRAME_SELECTOR_FC_OR_FB?"selector_is_fc_or_fb":"selector_other",f->next,f->fault,f->next<size?"true":"false");
    }
   }else if(insn.conditional){source_edge(j,"true",insn.next,size,false);source_edge(j,"false",insn.target,size,true);}
   else if(insn.op==S_JUMP)source_edge(j,"jump",insn.target,size,false);
   else if(insn.op==S_START_SCRIPT){
    if(insn.arg[0].kind==S_IMM&&!insn.arg[0].value)source_edge(j,"fallthrough",insn.next,size,false);
    else{source_target_edge(j,"call","global_script",&insn.arg[0],false);source_edge(j,"assumed_return",insn.next,size,true);}
   }else if(insn.op==S_CHAIN_SCRIPT){
    source_target_edge(j,"replace_context","global_script",&insn.arg[0],false);
   }else if(insn.op==S_STOP_SCRIPT){
    if(insn.arg[0].kind!=S_IMM||insn.arg[0].value)
     source_edge(j,"conditional_continue",insn.next,size,false);
   }else if(scumm_source_room_transition(cpu->env.version,full_profile,&insn)){
    source_target_edge(j,"room_transition","room_entry",&insn.arg[0],false);
    source_edge(j,"assumed_return_if_context_survives",insn.next,size,true);
   }else if(insn.op==S_YIELD)source_edge(j,"resume",insn.next,size,false);
   else if(insn.op!=S_STOP){
    bool uncertain=insn.op==S_ANIMATE||insn.op==S_WALK||insn.op==S_PRINT||insn.op==S_OVERRIDE||insn.op==S_ACTOR_ROOM;
    source_edge(j,uncertain?"assumed_fallthrough":"fallthrough",insn.next,size,false);
   }
  }
  g_string_append(j,"]}");
  if(!ok||!insn.size){stop="decode_fault";break;}
  if(insn.framing==S_FRAME_VALUE_DEPENDENT){stop="context_required";break;}
  pc=insn.next;stop=pc==size?"end":"limit";
 }
 g_string_append_printf(j,"],\"next_pc\":%u,\"stop\":\"%s\"}",pc,stop);
 return g_string_free(j,false);
}
static char *get_source_decode(Object *obj,Error **errp){return source_decode(obj,errp,false);}
static char *get_full_source_decode(Object *obj,Error **errp){return source_decode(obj,errp,true);}
static char *get_events(Object *obj,Error **errp)
{
 if(SCUMM_CPU(obj)->env.full_mode){error_setg(errp,"SCUMM_FULL: use events-3");return NULL;}
 if(!stopped(obj,errp))return NULL;
 ScummCPU *c=SCUMM_CPU(obj);GString *j=g_string_new(NULL);
 g_string_append_printf(j,"{\"schema\":\"%s\",\"version\":%u,\"sha256\":\"%s\",\"source\":",
  c->env.multiglobal ? "fdisbull-scumm-multiglobal-events-1" : "fdisbull-scumm-events-2",c->env.version,c->sha256);
 json_source(j,c);
 g_string_append_printf(j,",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64
  ",\"observation\":",c->trace->epoch,c->trace->control_generation);
 json_observation(j,c->trace);g_string_append(j,",\"records\":[");
 for(unsigned n=0;n<c->trace->count;n++){
  const ScummEvent *e=&c->trace->events[n];
  g_assert(e->kind<G_N_ELEMENTS(event_kinds)&&e->size<=SCUMM_INSN_MAX);
  g_string_append_printf(j,"%s{\"seq\":%" PRIu64 ",\"retired\":%" PRIu64
   ",\"control_generation\":%" PRIu64 ",\"channel\":%u,\"kind\":\"%s\","
   "\"pc\":%u,\"next\":%u,\"opcode\":%u,\"size\":%u,\"bytes\":",
   n?",":"",e->seq,e->retired,e->control_generation,e->channel,event_kinds[e->kind],
   e->pc,e->next,e->opcode,e->size);
  json_bytes(j,e->bytes,e->size);
  if (c->env.multiglobal) {
   unsigned id = e->source_script;
   g_string_append_printf(j, ",\"script_id\":%u,\"code_sha256\":\"%s\"", id, scumm_script_hash(c, id));
   if (c->room.enabled && id >= 256) {
    unsigned room_id = id - 256;
    g_string_append_printf(j, ",\"source_kind\":\"room_entry\",\"room_id\":%u,"
      "\"room_sha256\":\"%s\",\"body_offset\":%u",room_id,
      c->bank->sha256[S_RES_ROOM][room_id],c->room_entry_offset[room_id]);
   } else if(c->room.enabled) {
    g_string_append(j, ",\"source_kind\":\"global_script\"");
   }
  }
  g_string_append(j,",\"decoded\":");json_decoded(j,&e->insn);
  g_string_append(j,",\"resolved\":[");
  for(unsigned k=0;k<e->insn.count;k++)g_string_append_printf(j,"%s%u",k?",":"",e->resolved[k]);
  g_string_append(j,"],\"destination\":");
  if(e->has_destination)g_string_append_printf(j,"{\"index\":%u,\"before\":%u,\"after\":%u}",
   e->destination,e->destination_before,e->destination_after);
  else g_string_append(j,"null");
  g_string_append(j,",\"branch_taken\":");
  if(e->insn.op==S_JUMP||e->insn.conditional)g_string_append(j,e->branch_taken?"true":"false");
  else g_string_append(j,"null");
  /* Preserve the early-pilot placement/metadata arrays for existing readers. */
  g_string_append_printf(j,",\"actor\":%u,\"before\":[%u,%u,%u],\"after\":[%u,%u,%u],"
   "\"before_metadata\":[%u,%u,%u,%u,%u],\"after_metadata\":[%u,%u,%u,%u,%u]",
   e->actor,e->before.bound,e->before.x,e->before.y,e->after.bound,e->after.x,e->after.y,
   e->before.costume,e->before.sound,e->before.talk_color,e->before.name_pc,e->before.name_size,
   e->after.costume,e->after.sound,e->after.talk_color,e->after.name_pc,e->after.name_size);
  switch(e->kind){
  case S_EVENT_ACTOR:
   g_string_append(j,",\"before_actor\":");json_actor(j,c,&e->before,e->actor);
   g_string_append(j,",\"after_actor\":");json_actor(j,c,&e->after,e->actor);break;
  case S_EVENT_DEFAULT_COLOR:
   g_string_append_printf(j,",\"before_color\":%u,\"after_color\":%u",e->before_color,e->after_color);break;
  case S_EVENT_RESOURCE:{
   g_assert(e->resource_type<SCUMM_RESOURCE_TYPES&&e->resource_id<SCUMM_RESOURCE_SLOTS);
   const char *sha256=c->bank?c->bank->sha256[e->resource_type][e->resource_id]:"";
   g_string_append_printf(j,",\"type\":\"%s\",\"id\":%u,\"before_resource\":{",
    resource_types[e->resource_type],e->resource_id);
   json_resource_fields(j,&e->before_resource,sha256);
   g_string_append(j,"},\"after_resource\":{");json_resource_fields(j,&e->after_resource,sha256);
   g_string_append_c(j,'}');break;
  }
  case S_EVENT_CONTROL:
   g_string_append(j,",\"before_control\":");json_control(j,&e->before_control,NULL);
   g_string_append(j,",\"after_control\":");json_control(j,&e->after_control,NULL);break;
  case S_EVENT_VERB:
   g_string_append(j,",\"before_verb\":");json_verb(j,c,&e->before_verb,e->verb_slot);
   g_string_append(j,",\"after_verb\":");json_verb(j,c,&e->after_verb,e->verb_slot);
   g_string_append_printf(j,",\"before_ui_revision\":%" PRIu64
    ",\"after_ui_revision\":%" PRIu64,e->before_ui_revision,e->after_ui_revision);break;
  default:break;
  }
  g_string_append_c(j,'}');
 }
 g_string_append(j,"]}");return g_string_free(j,false);
}
static vaddr get_pc(CPUState *cs){return cpu_env(cs)->state.pc;}
static void set_pc(CPUState *cs,vaddr pc){cpu_env(cs)->state.pc=pc;}
static vaddr tb_logical_pc(CPUState *cs, const TranslationBlock *tb, vaddr pc)
{
 CPUArchState *env = cpu_env(cs);
 if (env->full_mode) {
  const ScummCodeView *view = scumm_view_get(&SCUMM_CPU(cs)->full_registry, tb->flags >> 3);
  g_assert(view);
  return pc - view->resource->guest_base - view->body_offset;
 }
 return env->multiglobal ? pc & 0xffffu : pc;
}
static void sync_tb(CPUState *cs,const TranslationBlock *tb)
{
 /* Full-profile TBs contain one instruction and the helper owns the logical
  * PC on every exit, including faults and slot replacement. A callback for
  * an older generation of the same view cannot safely overwrite that PC. */
 if(cpu_env(cs)->full_mode)return;
 set_pc(cs,tb_logical_pc(cs,tb,tb->pc));
}
static void restore(CPUState *cs,const TranslationBlock *tb,const uint64_t *d)
{
 if(cpu_env(cs)->full_mode)return;
 set_pc(cs,tb_logical_pc(cs,tb,d[0]));
}
static int mmu_index(CPUState *cs,bool ifetch){return MMU_USER_IDX;}
static bool has_work(CPUState *cs){return false;}
static bool interrupt(CPUState *cs,int request){return false;}
static hwaddr phys_debug(CPUState *cs,vaddr addr){return addr<(cpu_env(cs)->full_mode ? cpu_env(cs)->full_memory_limit : SCUMM_CPU(cs)->room.enabled ? 512u*SCUMM_CODE_MAX : cpu_env(cs)->multiglobal ? 256u*SCUMM_CODE_MAX : SCUMM_CODE_MAX)?addr:(hwaddr)-1;}
static bool tlb_fill(CPUState *cs,vaddr addr,int size,MMUAccessType access,int idx,bool probe,uintptr_t retaddr)
{
 vaddr limit=cpu_env(cs)->full_mode ? cpu_env(cs)->full_memory_limit : SCUMM_CPU(cs)->room.enabled ? 512u*SCUMM_CODE_MAX : cpu_env(cs)->multiglobal ? 256u*SCUMM_CODE_MAX : SCUMM_CODE_MAX;
 if(addr>=limit||size<1||(vaddr)size>limit-addr||access==MMU_DATA_STORE){
  if(!probe){helper_scumm_fetch_fault(cpu_env(cs));}
  return false;}
 tlb_set_page(cs,addr&TARGET_PAGE_MASK,addr&TARGET_PAGE_MASK,PAGE_READ|PAGE_EXEC,idx,TARGET_PAGE_SIZE);
 return true;
}
static void enter(CPUState *cs)
{
 CPUArchState *e=cpu_env(cs);
 ScummCPU *c=SCUMM_CPU(cs);
 if(c->root_enabled&&!c->root_pass_active){
  vm_stop(RUN_STATE_PAUSED);cs->exception_index=EXCP_INTERRUPT;return;
 }
 if(e->state.status==S_RETURN||e->state.status==S_FAULT||e->state.status==S_BLOCKED){
  e->run_retired=0;
  vm_stop(RUN_STATE_PAUSED);cs->exception_index=EXCP_INTERRUPT;return;}
 if(e->state.status==S_PENDING){e->run_retired=0;return;}
 if(e->state.status!=S_RUNNING){e->run_retired=0;e->state.status=S_RUNNING;}
}
static void leave(CPUState *cs)
{
 if(cpu_env(cs)->state.status==S_RUNNING&&(cs->stop||!runstate_is_running())){
  cpu_env(cs)->state.status=S_READY;
  scumm_root_boundary(SCUMM_CPU(cs));
 }
}
static int gdb_read(CPUState *cs,GByteArray *buf,int reg){return reg==0?gdb_get_reg32(buf,get_pc(cs)):0;}
static int gdb_write(CPUState *cs,uint8_t *buf,int reg){return 0;}
static const char *gdb_arch(CPUState *cs){return "scumm";}
static void reset_hold(Object *obj,ResetType type)
{
 ScummCPU *c=SCUMM_CPU(obj);
 ScummCPUClass *cc=SCUMM_CPU_GET_CLASS(obj);
 /* Reset has no Error ** channel; reject before parent or guest mutation. */
 if((c->env.full_mode&&!dialog_reset_available(c))||c->trace->control_generation==UINT64_MAX||c->trace->epoch==UINT64_MAX||!scumm_event3_can_clear(c)||
    (c->env.full_mode && (c->full.service_epoch==UINT64_MAX || c->full.clock_epoch==UINT64_MAX || (c->full.room_owned_context && (c->full.room_owned_context->generation==UINT64_MAX || c->full.room_owned_context->epoch==UINT64_MAX)) || (c->full.elevation_context && (c->full.elevation_context->generation==UINT64_MAX || c->full.elevation_context->epoch==UINT64_MAX)) || (c->full.camera_context && c->full.camera_context->current.generation==UINT64_MAX) || (c->full.ui_context && c->full.ui_context->ui.generation==UINT64_MAX) || (c->full.text_context && c->full.text_context->current.generation==UINT64_MAX) || (c->full.audio_context && c->full.audio_context->current.generation==UINT64_MAX) || (c->full.object_context && c->full.object_context->epoch==UINT64_MAX) || (c->full.resource_context_enabled && c->full.resource_epoch==UINT64_MAX)))){
  error_report("SCUMM_CONTROL: reset rejected: dialog/speech unavailable or generation exhausted");return;}
 VerbAuthorityResetPlan verb_plan;V0BitsReset bits_plan;
 if(!bits_reset_prepare(c,&bits_plan)){error_report("SCUMM_CONTROL: bitvars reset unavailable");return;}
 if(!verb_reset_prepare(c,&verb_plan)){error_report("SCUMM_CONTROL: verb reset unavailable");return;}
 if(cc->parent_phases.hold){cc->parent_phases.hold(obj,type);}
 restart(c,&verb_plan,&bits_plan);
}
static void realize(DeviceState *dev,Error **errp)
{
 CPUState *cs=CPU(dev);ScummCPUClass *cc=SCUMM_CPU_GET_CLASS(dev);
 Error *err=NULL;cpu_exec_realizefn(cs,&err);
 if(err){error_propagate(errp,err);return;}
 qemu_init_vcpu(cs);cpu_reset(cs);cc->parent_realize(dev,errp);
}
static void instance_init(Object *obj)
{
 ScummCPU *c=SCUMM_CPU(obj);c->trace=g_new0(ScummTrace,1);
 c->trace->capacity=SCUMM_EVENT_MAX;c->env.budget=100000;c->decode_limit=64;
 const char *n[]={"scumm-observation-mask","scumm-observation-capacity","scumm-step-budget","scumm-decode-pc","scumm-decode-limit"};
 for(unsigned k=0;k<G_N_ELEMENTS(n);k++)object_property_add(obj,n[k],"uint64",get_uint,set_uint,NULL,(void *)(uintptr_t)k);
 object_property_add_bool(obj,"scumm-restart",NULL,set_restart);
 object_property_add_bool(obj,"scumm-root-pass",NULL,set_root_pass);
 object_property_add_bool(obj,"scumm-full-pass",NULL,set_full_pass);
 object_property_add_str(obj,"scumm-full-clock",NULL,set_full_clock);
 object_property_add_str(obj,"scumm-full-camera-frame",NULL,set_full_camera_frame);
 object_property_add_str(obj,"scumm-full-scheduler-json",get_full_scheduler,NULL);
 object_property_add_str(obj,"scumm-root-json",get_root_state,NULL);
 object_property_add_str(obj,"scumm-room-json",get_room_state,NULL);
 object_property_add_str(obj,"scumm-object-json",get_objects,NULL);
 object_property_add_bool(obj,"scumm-observation-clear",NULL,set_clear);
 object_property_add_str(obj,"scumm-state-json",get_state,NULL);
 object_property_add_str(obj,"scumm-full-state-json",get_full_state,NULL);
 object_property_add_str(obj,"scumm-full-objects-json",get_full_objects,NULL);
 object_property_add_str(obj,"scumm-full-actors-json",get_full_actors,NULL);
 object_property_add_str(obj,"scumm-full-v0-bitvars-json",get_full_v0_bits,NULL);
 object_property_add_str(obj,"scumm-full-verbs-json",get_full_verbs,NULL);
 object_property_add_str(obj,"scumm-full-room-owned-json",get_full_room_owned,NULL);
 object_property_add_str(obj,"scumm-full-room-continuation-json",get_full_room_continuation,NULL);
 object_property_add_str(obj,"scumm-full-actor-elevation-json",get_full_actor_elevation,NULL);
 object_property_add_str(obj,"scumm-full-actor-palette-json",get_full_actor_palette,NULL);
 object_property_add_str(obj,"scumm-full-actor-names-json",get_full_actor_names,NULL);
 object_property_add_str(obj,"scumm-full-pending-json",get_full_pending,NULL);
 object_property_add_str(obj,"scumm-full-resources-json",get_full_resources,NULL);
 object_property_add_str(obj,"scumm-full-resource-context-json",get_full_resource_context,NULL);
 object_property_add_str(obj,"scumm-full-actor-costume-state-json",get_full_actor_costume,NULL);
 object_property_add_str(obj,"scumm-full-actor-geometry-json",get_full_actor_geometry,NULL);
 object_property_add_str(obj,"scumm-full-actor-presentation-json",get_full_actor_presentation,NULL);
 object_property_add_str(obj,"scumm-full-actor-show-scale-json",get_full_actor_show_scale,NULL);
 object_property_add_str(obj,"scumm-full-actor-v0-json",get_full_actor_v0,NULL);
 object_property_add_str(obj,"scumm-full-object-context-json",get_full_object_context,NULL);
 object_property_add_str(obj,"scumm-full-audio-json",get_full_audio,NULL);
 object_property_add_str(obj,"scumm-full-camera-json",get_full_camera,NULL);
 object_property_add_str(obj,"scumm-full-ui-json",get_full_ui,NULL);
 object_property_add_str(obj,"scumm-full-text-json",get_full_text,NULL);
 object_property_add_str(obj,"scumm-full-dialog-json",get_full_dialog,NULL);
 object_property_add_str(obj,"scumm-full-audio-talk-json",get_full_audio_talk,NULL);
 object_property_add_str(obj,"scumm-full-random-reply",NULL,set_full_random_reply);
 object_property_add_str(obj,"scumm-scene-json",get_scene,NULL);
 object_property_add_str(obj,"scumm-decode-json",get_decode,NULL);
 const char *source_props[]={"scumm-source-kind","scumm-source-id","scumm-source-pc"};
 for(unsigned k=0;k<G_N_ELEMENTS(source_props);k++)object_property_add(obj,source_props[k],"uint64",get_source_uint,set_source_uint,NULL,(void *)(uintptr_t)k);
 object_property_add_str(obj,"scumm-source-decode-json",get_source_decode,NULL);
 object_property_add(obj,"scumm-full-source-view","uint64",get_full_view,set_full_view,NULL,NULL);
 object_property_add_str(obj,"scumm-full-source-decode-json",get_full_source_decode,NULL);
 object_property_add_str(obj,"scumm-events-json",get_events,NULL);
 object_property_add_bool(obj,"scumm-events3-enabled",get_events3_enabled,set_events3_enabled);
 object_property_add_str(obj,"scumm-events3-json",get_events3,NULL);
 object_property_add_str(obj,"scumm-runtime-json",get_runtime,NULL);
}
static void instance_finalize(Object *obj)
{ScummCPU *c=SCUMM_CPU(obj);g_free(c->trace);g_free(c->full.actor_stand_frames);g_free(c->full.actor_redirect_frames);g_free(c->full.actor_walk_scripts);g_free(c->full.actor_names);g_free(c->full.elevation_context);g_free(c->full.room_owned_context);g_free(c->full.actor_palette);g_free(c->full.initial_actor_palette);g_free(c->full.actor.state.actors);g_free(c->full.actor.initial);g_free(c->full_views);g_free(c->full_room_executables);g_free(c->full.resources);full_resource_catalog_free(c->full.resource_admission);actor_costume_catalog_free(c->full.costume_context);actor_presentation_catalog_free(c->full.presentation_context);actor_show_scale_catalog_free(c->full.show_scale_context);actor_v0_catalog_free(c->full.v0_context);object_context_free(c->full.object_context);audio_catalog_free(c->full.audio_context);scumm_camera_catalog_free(c->full.camera_context);scumm_ui_catalog_free(c->full.ui_context);text_catalog_free(c->full.text_context);verb_catalog_free(c->full.verb_declaration);g_free(c->full.v0_bits_context);g_free(c->full.verb_authority);g_free(c->full.verb_complement);g_free(c->full.verb_provenance);dialog_declaration_free(c->full.dialog_declaration);dialog_catalog_free(c->full.dialog_context);g_free(c->full.geometry_context);g_free(c->full.resource_shadow);g_free(c->full.resource_shadow_initial);g_free(c->full.vars);g_free((void *)c->full.object_catalog.entries);g_free(c->full.object_tables.owner);g_free(c->full.object_tables.state);g_free(c->full.initial_owner);g_free(c->full.initial_state);scumm_event3_free(c->event3);g_free(c->scheduler);scumm_resource_bank_free(c->bank);}
static const struct SysemuCPUOps sysemu_ops={.has_work=has_work,.get_phys_page_debug=phys_debug};
static const TCGCPUOps tcg_ops={.initialize=scumm_tcg_init,.translate_code=scumm_cpu_translate_code,
 .synchronize_from_tb=sync_tb,.restore_state_to_opc=restore,.cpu_exec_enter=enter,.cpu_exec_exit=leave,
 .cpu_exec_halt=has_work,.cpu_exec_interrupt=interrupt,.tlb_fill=tlb_fill};
static void class_init(ObjectClass *oc,void *data)
{
 DeviceClass *dc=DEVICE_CLASS(oc);CPUClass *cc=CPU_CLASS(oc);ScummCPUClass *sc=SCUMM_CPU_CLASS(oc);
 device_class_set_parent_realize(dc,realize,&sc->parent_realize);
 resettable_class_set_parent_phases(RESETTABLE_CLASS(oc),NULL,reset_hold,NULL,&sc->parent_phases);
 cc->mmu_index=mmu_index;cc->get_pc=get_pc;cc->set_pc=set_pc;
 cc->gdb_read_register=gdb_read;cc->gdb_write_register=gdb_write;
 cc->gdb_core_xml_file="scumm-core.xml";cc->gdb_arch_name=gdb_arch;
 cc->tcg_ops=&tcg_ops;cc->sysemu_ops=&sysemu_ops;
}
static const TypeInfo cpu_type={.name=TYPE_SCUMM_CPU,.parent=TYPE_CPU,.instance_size=sizeof(ScummCPU),
 .instance_init=instance_init,.instance_finalize=instance_finalize,
 .class_size=sizeof(ScummCPUClass),.class_init=class_init};
static void register_types(void){type_register_static(&cpu_type);}
type_init(register_types)
