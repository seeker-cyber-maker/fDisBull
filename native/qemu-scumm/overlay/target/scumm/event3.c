/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "actor_visible_events.h"
#include "actor_visible_moving_events.h"
#include "actor_v0_animate_events.h"
#include "audio_events.h"
#include "object_inventory_events.h"
#include "object_visual_intrinsic_events.h"
#include "room_color_events.h"
#include "room_same_load_events.h"
#include "room_start_events.h"
#include "verb_events.h"
#include "v0_bitvars_callsite.h"
#include "v0_bitvars_events.h"
#include "set_box_flags_callsite.h"
#include "set_box_flags_events.h"
#include "verb_complement_callsite.h"
#include "narrator_events.h"
#include "cpu.h"
#include "event3.h"
#include "transaction.h"
#include "handler_registry.h"

typedef struct ScummSlotBefore {
 uint64_t generation;
 uint16_t script_id;
 uint8_t status,scope;
 int32_t delay;
} ScummSlotBefore;
struct ScummEvent3 {
 ScummTxnJournal journal;
 ScummTxnBatch batch;
 ScummTxnRecord *records;
 ScummChange *changes;
 ScummActor actors[SCUMM_ACTORS];
 ScummVerb verbs[SCUMM_VERBS];
 ScummControl control;
 uint8_t default_talk_color;
 ScummResource resources[SCUMM_RESOURCE_TYPES][SCUMM_RESOURCE_SLOTS];
 ScummSlotBefore slots[SCUMM_SCHED_MAX_SLOTS];
 uint16_t lights, room_id, object_count;
 uint16_t legacy_range_before[256];
 uint8_t redraw, room_phase, room_setup;
 bool full_resident[1024];
 uint8_t resource_resident[1024], resource_locked[1024];
 ScummLiveRoomObject objects[256];
};
ScummEvent3 *scumm_event3_new(uint64_t epoch)
{
 ScummEvent3 *e=g_new0(ScummEvent3,1);
 e->records=g_new0(ScummTxnRecord,SCUMM_EVENT_MAX);
 e->changes=g_new0(ScummChange,SCUMM_EVENT_MAX);
 e->journal.records=e->records;e->journal.capacity=SCUMM_EVENT_MAX;e->journal.epoch=epoch;
 return e;
}
void scumm_event3_free(ScummEvent3 *e)
{if(e){g_free(e->records);g_free(e->changes);g_free(e);}}
static void set_source(ScummTxnIdentity *identity,ScummCPU *cpu)
{
 unsigned active=cpu->env.multiglobal?cpu->env.active_script:0;
 if(cpu->env.full_mode){
  identity->source_kind=3;identity->source_id=cpu->env.view_id;
  const ScummCodeView *view=scumm_view_get(&cpu->full_registry,cpu->env.view_id);
  identity->resource_kind=view->resource->kind;identity->resource_id=view->resource->id;
  identity->body_offset=view->body_offset;identity->body_size=view->body_size;
  g_strlcpy(identity->resource_sha256,view->resource->sha256,sizeof(identity->resource_sha256));
  g_strlcpy(identity->code_sha256,view->body_sha256,sizeof(identity->code_sha256));
  if(cpu->scheduler){identity->slot=cpu->active_slot;identity->slot_generation=cpu->scheduler->slots[cpu->active_slot].starts;}
  return;
 }
 identity->source_id=active;
 identity->source_kind=cpu->env.multiglobal?(active>=256?2:1):0;
 identity->resource_kind=active>=256?S_RES_ROOM:S_RES_SCRIPT;
 identity->resource_id=active>=256?active-256:active;
 identity->body_offset=active>=256?cpu->room_entry_offset[active-256]:cpu->env.multiglobal?4:0;
 identity->body_size=cpu->env.code_size;
 g_strlcpy(identity->code_sha256,cpu->sha256,sizeof(identity->code_sha256));
 if(cpu->bank && cpu->env.multiglobal)
  g_strlcpy(identity->resource_sha256,cpu->bank->sha256[identity->resource_kind][identity->resource_id],sizeof(identity->resource_sha256));
 if(cpu->scheduler){identity->slot=cpu->env.multiglobal?cpu->active_slot:1;identity->slot_generation=cpu->scheduler->slots[identity->slot].starts;}
}
void scumm_event3_begin(ScummCPU *cpu,unsigned mask)
{
 ScummEvent3 *e=cpu->event3;ScummInsn insn;ScummTxnIdentity identity={0};
 if(!e || !mask)return;
 identity.pc=cpu->env.state.pc;identity.phase=SCUMM_TXN_RETIRED;
 identity.retired=cpu->env.state.retired;
 identity.operation_id=identity.retired==UINT64_MAX?0:identity.retired+1;set_source(&identity,cpu);
 const uint8_t *code=scumm_active_code(cpu);
 bool decoded=cpu->env.full_mode?
  scumm_full_decode(cpu->env.version,cpu->env.dialect,code,cpu->env.code_size,identity.pc,&cpu->full,&insn):
  scumm_decode_state(cpu->env.version,SCUMM_DIALECT_CLASSIC,code,cpu->env.code_size,identity.pc,&cpu->env.state,&insn);
 if(decoded){
  identity.opcode=insn.opcode;identity.size=insn.size;identity.has_decoded=1;identity.decoded=insn;
  if(identity.size<=SCUMM_INSN_MAX)memcpy(identity.bytes,code+identity.pc,identity.size);
  if(!cpu->env.full_mode && (mask&SCUMM_OBS_DISASM) && insn.op==S_RANGE)
   memcpy(e->legacy_range_before,cpu->env.state.vars,sizeof(e->legacy_range_before));
 }
 scumm_txn_begin(&e->batch,mask,&identity,e->changes,SCUMM_EVENT_MAX);
 if(!(mask&SCUMM_OBS_SCENE))return;
 memcpy(e->actors,cpu->env.state.actors,sizeof(e->actors));
 memcpy(e->verbs,cpu->runtime.verbs,sizeof(e->verbs));
 scumm_control_snapshot(&cpu->env.state,&cpu->runtime,&e->control);
 if(cpu->env.full_mode && cpu->full.camera_context)e->control.camera_mode=cpu->full.camera_context->current.mode;
 e->default_talk_color=cpu->env.state.default_talk_color;
 memcpy(e->resources,cpu->runtime.resources,sizeof(e->resources));
 for(uint32_t n=0;n<cpu->full.resource_count;n++)e->full_resident[n]=cpu->full.resources[n].resident;
 if(cpu->full.resource_context_enabled)for(size_t n=0;n<cpu->full.resource_runtime.catalog.entry_count;n++){
  e->resource_resident[n]=cpu->full.resource_entries[n].resident;
  e->resource_locked[n]=cpu->full.resource_entries[n].locked;
 }
 e->lights=cpu->env.state.vars[12];e->redraw=cpu->runtime.full_redraw;
 e->room_id=cpu->runtime.current_room;e->room_phase=cpu->room.phase;e->room_setup=cpu->room.setup;
 e->object_count=cpu->room.live_object_count;
 memcpy(e->objects,cpu->room.live_objects,sizeof(e->objects));
 memset(e->slots,0,sizeof(e->slots));
 if(cpu->scheduler)for(unsigned i=0;i<cpu->scheduler->slot_capacity;i++){
  ScummSchedSlot *slot=&cpu->scheduler->slots[i];
  e->slots[i]=(ScummSlotBefore){slot->starts,slot->script_id,slot->status,slot->scope,slot->delay};
 }
}
static void change(ScummTxnBatch *batch,unsigned domain,unsigned field,unsigned subject,uint64_t before,uint64_t after)
{
 if(before==after)return;
 ScummChange value={.domain=domain,.field=field,.subject=subject,.before=before,.after=after};
 scumm_txn_change(batch,&value);
}
static void change_force(ScummTxnBatch *batch,unsigned domain,unsigned field,unsigned subject,uint64_t before,uint64_t after)
{
 ScummChange value={.domain=domain,.field=field,.subject=subject,.before=before,.after=after};
 scumm_txn_change(batch,&value);
}
static void costume_change(ScummCPU *cpu,ScummTxnBatch *batch,unsigned field,
                           unsigned subject,uint64_t before,uint64_t after,
                           uint32_t source_id,const char *source_sha256)
{
 if(before==after)return;
 ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=field,.subject=subject,
                    .source_id=source_id,.before=before,.after=after};
 g_strlcpy(value.source_sha256,source_sha256&&*source_sha256?source_sha256:cpu->full_catalog_sha256,sizeof(value.source_sha256));
 scumm_txn_change(batch,&value);
}
static void change_span(ScummTxnBatch *batch,unsigned domain,unsigned field,unsigned subject,
                        unsigned source_id,unsigned old_pc,unsigned old_size,unsigned new_pc,unsigned new_size)
{
 if(old_pc==new_pc && old_size==new_size)return;
 ScummChange value={.domain=domain,.field=field,.subject=subject,.source_id=source_id,
                    .value_kind=SCUMM_VALUE_SPAN,.before_source_id=source_id,.after_source_id=source_id,
                    .before_span=old_pc,.before_size=old_size,.after_span=new_pc,.after_size=new_size};
 scumm_txn_change(batch,&value);
}
static void collect_scene(ScummCPU *cpu,unsigned boundary)
{
 ScummEvent3 *e=cpu->event3;ScummTxnBatch *b=&e->batch;
 change(b,SCUMM_CHANGE_CONTROL,SCUMM_CONTROL_LIGHTS,0,e->lights,cpu->env.state.vars[12]);
 if(!(cpu->env.full_mode && cpu->full.room_owned_context))change(b,SCUMM_CHANGE_CONTROL,SCUMM_CONTROL_REDRAW,0,e->redraw,cpu->runtime.full_redraw);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_DEFAULT_TALK_COLOR,0,e->default_talk_color,cpu->env.state.default_talk_color);
 ScummControl now;scumm_control_snapshot(&cpu->env.state,&cpu->runtime,&now);
#define CONTROL(field, member) change(b,SCUMM_CHANGE_CONTROL,field,0,e->control.member,now.member)
 CONTROL(SCUMM_CONTROL_CURSOR,cursor_visible);
 if(!(cpu->env.full_mode && cpu->full.camera_context))CONTROL(SCUMM_CONTROL_CAMERA,camera_mode);
 CONTROL(SCUMM_CONTROL_USER_STATE,user_state);CONTROL(SCUMM_CONTROL_USER_PUT,user_put);
 CONTROL(SCUMM_CONTROL_CUTSCENE,cutscene_active);CONTROL(SCUMM_CONTROL_SAVED_USER,saved_user_state);
 CONTROL(SCUMM_CONTROL_SAVED_ROOM,saved_room);CONTROL(SCUMM_CONTROL_SAVED_CAMERA,saved_camera_mode);
 CONTROL(SCUMM_CONTROL_SAVED_CURSOR,saved_cursor);CONTROL(SCUMM_CONTROL_OVERRIDE_PC,override_pc);
 CONTROL(SCUMM_CONTROL_OVERRIDE_SCRIPT,override_script);CONTROL(SCUMM_CONTROL_SENTENCE_COUNT,sentence_count);
 CONTROL(SCUMM_CONTROL_UI_REVISION,ui_revision);
 for(unsigned n=0;n<6;n++)change(b,SCUMM_CHANGE_CONTROL,SCUMM_CONTROL_VAR21+n,0,e->control.vars[n],now.vars[n]);
#undef CONTROL
 for(unsigned i=0;i<SCUMM_ACTORS;i++){
  ScummActor *a=&e->actors[i],*z=&cpu->env.state.actors[i];
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_X,i,a->x,z->x);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_Y,i,a->y,z->y);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_ROOM,i,a->room,z->room);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME,i,a->costume,z->costume);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_BOUND,i,a->bound,z->bound);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_SOUND,i,a->sound,z->sound);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_TALK_COLOR,i,a->talk_color,z->talk_color);
  change_span(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_NAME_SPAN,i,cpu->runtime.script_id,a->name_pc,a->name_size,z->name_pc,z->name_size);
  for(unsigned n=0;n<32;n++)change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_PALETTE,i*32+n,
      (a->palette_known[n]<<8)|a->palette[n],(z->palette_known[n]<<8)|z->palette[n]);
 }
 if(!(cpu->env.full_mode && cpu->full.verb_authority))for(unsigned i=0;i<SCUMM_VERBS;i++){
  ScummVerb *a=&e->verbs[i],*z=&cpu->runtime.verbs[i];
#define VERB(field, member) change(b,SCUMM_CHANGE_VERB,field,i,a->member,z->member)
  VERB(SCUMM_VERB_ID,id);VERB(SCUMM_VERB_X,x);VERB(SCUMM_VERB_Y,y);VERB(SCUMM_VERB_SAVEID,saveid);
  VERB(SCUMM_VERB_IMG,imgindex);VERB(SCUMM_VERB_COLOR,color);VERB(SCUMM_VERB_HICOLOR,hicolor);
  VERB(SCUMM_VERB_DIMCOLOR,dimcolor);VERB(SCUMM_VERB_TYPE,type);VERB(SCUMM_VERB_CHARSET,charset);
  VERB(SCUMM_VERB_MODE,mode);VERB(SCUMM_VERB_KEY,key);VERB(SCUMM_VERB_CENTER,center);VERB(SCUMM_VERB_PREP,prep);
#undef VERB
  change_span(b,SCUMM_CHANGE_VERB,SCUMM_VERB_NAME_SPAN,i,cpu->runtime.script_id,a->name_pc,a->name_size,z->name_pc,z->name_size);
 }
 for(unsigned type=0;type<SCUMM_RESOURCE_TYPES;type++)for(unsigned id=0;id<SCUMM_RESOURCE_SLOTS;id++){
  ScummResource *a=&e->resources[type][id],*z=&cpu->runtime.resources[type][id];unsigned subject=type*256+id;
  change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_AVAILABLE,subject,a->available,z->available);
  change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_RESIDENT,subject,a->resident,z->resident);
  change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_LOCKED,subject,a->locked,z->locked);
 }
 if(cpu->env.full_mode)for(uint32_t n=0;n<cpu->full.resource_count;n++){
  ScummFullResource *r=&cpu->full.resources[n];
  if(e->full_resident[n]!=r->resident){
   ScummChange value={.domain=SCUMM_CHANGE_RESOURCE,.field=SCUMM_RESOURCE_FULL_SCRIPT_RESIDENT,
                      .subject=r->source.id,.source_id=r->view_id,.before=e->full_resident[n],.after=r->resident};
   g_strlcpy(value.source_sha256,r->source.sha256,sizeof(value.source_sha256));
   scumm_txn_change(b,&value);
  }
 }
 if(cpu->full.resource_context_enabled)for(size_t n=0;n<cpu->full.resource_runtime.catalog.entry_count;n++){
  const FullResourceEntry *entry=&cpu->full.resource_entries[n];uint32_t type;
  if(!full_resource_scumm_from_kind(entry->kind,&type))continue;
  for(unsigned field=0;field<2;field++){
   if(!field && cpu->full_capture.has_costume_change && cpu->full_capture.costume_resource_loaded &&
      entry->identity.view_id==cpu->full_capture.costume_resource_id)continue;
   if(!field && cpu->full_capture.has_v0_animate_change && cpu->full_capture.v0_resource_loaded &&
      entry->identity.view_id==cpu->full_capture.v0_resource_view)continue;
   if(!field && cpu->full_capture.has_moving_change &&
      ((cpu->full_capture.moving_old_loaded && entry->identity.view_id==cpu->full_capture.moving_old_view) ||
       (cpu->full_capture.moving_new_loaded && entry->identity.view_id==cpu->full_capture.moving_new_view)))continue;
   if(!field && cpu->full_capture.has_show_change && cpu->full_capture.show_resource_loaded &&
      entry->identity.view_id==cpu->full_capture.show_resource_id)continue;
   unsigned before=field?e->resource_locked[n]:e->resource_resident[n];
   unsigned after=field?entry->locked:entry->resident;
   if(before==after)continue;
   ScummChange value={.domain=SCUMM_CHANGE_RESOURCE,
    .field=field?SCUMM_RESOURCE_FULL_LOCKED:SCUMM_RESOURCE_FULL_RESIDENT,
    .subject=(type<<16)|(uint16_t)entry->id,.source_id=(uint32_t)entry->identity.view_id,
    .before=before,.after=after};
   for(unsigned k=0;k<32;k++)g_snprintf(value.source_sha256+2*k,3,"%02x",entry->identity.sha256[k]);
   scumm_txn_change(b,&value);
  }
 }
 change(b,SCUMM_CHANGE_ROOM,SCUMM_ROOM_ID,0,e->room_id,cpu->runtime.current_room);
 change(b,SCUMM_CHANGE_ROOM,SCUMM_ROOM_PHASE,0,e->room_phase,cpu->room.phase);
 change(b,SCUMM_CHANGE_ROOM,SCUMM_ROOM_SETUP,0,e->room_setup,cpu->room.setup);
 for(unsigned i=0;i<MAX(e->object_count,cpu->room.live_object_count);i++){
  ScummLiveRoomObject zero={0};
  ScummLiveRoomObject *a=i<e->object_count?&e->objects[i]:&zero;
  ScummLiveRoomObject *z=i<cpu->room.live_object_count?&cpu->room.live_objects[i]:&zero;
  bool newly_created=i>=e->object_count,removed=i>=cpu->room.live_object_count;
  change(b,SCUMM_CHANGE_OBJECT,SCUMM_OBJECT_LOCAL_SLOT,i+1,a->id,z->id);
#define OBJECT(field, member) do { if(newly_created||removed)change_force(b,SCUMM_CHANGE_OBJECT,field,i+1,a->member,z->member); else change(b,SCUMM_CHANGE_OBJECT,field,i+1,a->member,z->member); } while(0)
  OBJECT(SCUMM_OBJECT_X,x);OBJECT(SCUMM_OBJECT_Y,y);OBJECT(SCUMM_OBJECT_WIDTH,width);OBJECT(SCUMM_OBJECT_HEIGHT,height);
  OBJECT(SCUMM_OBJECT_WALK_X,walk_x);OBJECT(SCUMM_OBJECT_WALK_Y,walk_y);OBJECT(SCUMM_OBJECT_PARENT,parent);
  OBJECT(SCUMM_OBJECT_PARENT_STATE,parent_state);OBJECT(SCUMM_OBJECT_DIRECTION,direction);
  OBJECT(SCUMM_OBJECT_OBIM_OFFSET,obim_offset);OBJECT(SCUMM_OBJECT_OBCD_OFFSET,obcd_offset);OBJECT(SCUMM_OBJECT_OBCD_SIZE,obcd_size);
#undef OBJECT
 }
 for(size_t i=0;i<b->count;i++){
  ScummChange *value=&b->changes[i];const char *hash=value->source_sha256;
  if(value->domain==SCUMM_CHANGE_OBJECT){
   if(cpu->env.full_mode && !value->has_object_target){value->source_id=0;hash=cpu->full_catalog_sha256;}
   else if(!cpu->env.full_mode){value->source_id=cpu->room.target;
    if(cpu->bank && value->source_id<256)hash=cpu->bank->sha256[S_RES_ROOM][value->source_id];}
  }else if(value->domain==SCUMM_CHANGE_SERVICE){
   value->source_id=b->identity.source_id;hash=b->identity.code_sha256;
  }else if(value->domain==SCUMM_CHANGE_RESOURCE && cpu->bank){
   hash=cpu->bank->sha256[value->subject/256][value->subject%256];
  }else if(!cpu->env.full_mode && ((value->domain==SCUMM_CHANGE_ACTOR && value->field==SCUMM_ACTOR_NAME_SPAN)||
           (value->domain==SCUMM_CHANGE_VERB && value->field==SCUMM_VERB_NAME_SPAN))){
   hash=cpu->env.multiglobal?scumm_script_hash(cpu,value->source_id):cpu->sha256;
  }
  if(hash!=value->source_sha256)g_strlcpy(value->source_sha256,hash,sizeof(value->source_sha256));
  if(value->value_kind==SCUMM_VALUE_SPAN && !cpu->env.full_mode){
   g_strlcpy(value->before_source_sha256,hash,sizeof(value->before_source_sha256));
   g_strlcpy(value->after_source_sha256,hash,sizeof(value->after_source_sha256));
  }
 }
 if(cpu->scheduler)for(unsigned i=1;i<cpu->scheduler->slot_capacity;i++){
  ScummSchedSlot *z=&cpu->scheduler->slots[i];ScummSlotBefore *a=&e->slots[i];
  change(b,SCUMM_CHANGE_SLOT,SCUMM_SLOT_STATUS_FIELD,i,a->status,z->status);
  change(b,SCUMM_CHANGE_SLOT,SCUMM_SLOT_IDENTITY_FIELD,i,((unsigned)a->scope<<16)|a->script_id,((unsigned)z->scope<<16)|z->script_id);
  change(b,SCUMM_CHANGE_SLOT,SCUMM_SLOT_GENERATION_FIELD,i,a->generation,z->starts);
  if(a->delay!=z->delay){ScummChange value={.domain=SCUMM_CHANGE_SLOT,.field=SCUMM_SLOT_DELAY_FIELD,.subject=i,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=a->delay,.after_signed=z->delay};scumm_txn_change(b,&value);}
 }
 if(boundary==S_WAIT){
  ScummChange yielded={.domain=cpu->scheduler?SCUMM_CHANGE_SLOT:SCUMM_CHANGE_CONTROL,
   .field=cpu->scheduler?SCUMM_SLOT_YIELD_FIELD:SCUMM_CONTROL_YIELD,.subject=b->identity.slot,.before=0,.after=1};
  scumm_txn_change(b,&yielded);
 }
}
static void transfer(ScummCPU *cpu,ScummTxnTransfer *out)
{
 memset(out,0,sizeof(*out));out->has_active=1;out->active_pc=cpu->env.state.pc;
 out->active_cpu_status=cpu->env.state.status;out->active_has_slot=cpu->scheduler!=NULL;
 if(cpu->scheduler){
  unsigned slot=cpu->env.multiglobal?cpu->active_slot:1;
  out->active_slot_status=cpu->scheduler->slots[slot].status;
  out->active_runnable=out->active_slot_status==SCUMM_SLOT_RUNNABLE;
 }else out->active_runnable=cpu->env.state.status==S_READY||cpu->env.state.status==S_RUNNING||cpu->env.state.status==S_BUDGET;
 out->active_slot=cpu->scheduler?(cpu->env.multiglobal?cpu->active_slot:1):0;out->active_source_id=cpu->env.full_mode?cpu->env.view_id:cpu->env.multiglobal?cpu->env.active_script:0;
 out->active_source_kind=cpu->env.full_mode?3:cpu->env.multiglobal?(cpu->env.active_script>=256?2:1):0;
 g_strlcpy(out->active_code_sha256,cpu->sha256,sizeof(out->active_code_sha256));
 if(cpu->scheduler)out->active_generation=cpu->scheduler->slots[out->active_slot].starts;
 if(cpu->env.multiglobal){
  for(unsigned depth=cpu->nested_depth;depth>0;depth--){
   unsigned pos=depth-1,slot=cpu->nested[pos].slot;
   ScummSchedSlot *parent=&cpu->scheduler->slots[slot];
   if(parent->status==SCUMM_SLOT_RUNNABLE && parent->starts==cpu->nested[pos].generation){
    out->has_caller=1;out->caller_slot=slot;out->caller_generation=parent->starts;
    out->caller_source_id=cpu->env.full_mode?scumm_full_script_view(cpu,parent->script_id):parent->script_id;out->caller_source_kind=cpu->env.full_mode?3:parent->scope==SCUMM_SCOPE_ROOM?2:1;
    out->caller_pc=parent->pc;g_strlcpy(out->caller_code_sha256,scumm_script_hash(cpu,parent->script_id),sizeof(out->caller_code_sha256));
    break;
   }
  }
 }
}
void scumm_event3_clock(ScummCPU *cpu,uint64_t epoch,uint64_t id,uint32_t delta,unsigned slot,int32_t before,int32_t after,unsigned old_status,unsigned new_status)
{
 ScummEvent3 *event=cpu->event3;
 if(!event || !(cpu->env.mask&SCUMM_OBS_SCENE))return;
 ScummSchedSlot *entry=&cpu->scheduler->slots[slot];
 uint32_t view_id=scumm_full_script_view(cpu,entry->script_id);
 const ScummCodeView *view=scumm_view_get(&cpu->full_registry,view_id);
 ScummTxnIdentity identity={0};identity.phase=SCUMM_TXN_CLOCK;identity.tick=id;identity.clock_epoch=epoch;identity.clock_delta=delta;
 identity.retired=cpu->env.state.retired;identity.source_kind=3;identity.source_id=view_id;
 identity.resource_kind=view->resource->kind;identity.resource_id=view->resource->id;
 identity.body_offset=view->body_offset;identity.body_size=view->body_size;
 identity.slot=slot;identity.slot_generation=entry->starts;identity.pc=identity.next_pc=entry->pc;
 g_strlcpy(identity.resource_sha256,view->resource->sha256,sizeof(identity.resource_sha256));
 g_strlcpy(identity.code_sha256,view->body_sha256,sizeof(identity.code_sha256));
 ScummTxnBatch batch;ScummChange changes[2];
 scumm_txn_begin(&batch,cpu->env.mask,&identity,changes,G_N_ELEMENTS(changes));
 if(before!=after){ScummChange change={.domain=SCUMM_CHANGE_SLOT,.field=SCUMM_SLOT_DELAY_FIELD,.subject=slot,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=before,.after_signed=after};scumm_txn_change(&batch,&change);}
 if(old_status!=new_status){ScummChange change={.domain=SCUMM_CHANGE_SLOT,.field=SCUMM_SLOT_STATUS_FIELD,.subject=slot,.before=old_status,.after=new_status};scumm_txn_change(&batch,&change);}
 transfer(cpu,&batch.transfer);event->journal.capacity=cpu->trace->capacity;event->journal.generation=cpu->trace->control_generation;
 scumm_txn_commit(&event->journal,&batch);
}
void scumm_event3_camera_frame(ScummCPU *cpu,uint64_t epoch,uint64_t id,
 const ScummCameraResult *camera,int32_t position_before,int32_t position_after,
 unsigned old_start,unsigned old_end,unsigned new_start,unsigned new_end,
 uint64_t ui_before,uint64_t ui_after)
{
 ScummEvent3 *event=cpu->event3;
 if(!event || !(cpu->env.mask&SCUMM_OBS_SCENE))return;
 ScummTxnIdentity identity={0};identity.phase=SCUMM_TXN_INPUT;identity.tick=id;identity.clock_epoch=epoch;
 identity.retired=cpu->env.state.retired;identity.pc=identity.next_pc=cpu->env.state.pc;
 set_source(&identity,cpu);
 ScummTxnBatch batch;ScummChange changes[24];
 scumm_txn_begin(&batch,cpu->env.mask,&identity,changes,G_N_ELEMENTS(changes));
 if(position_before!=position_after){ScummChange v={.domain=SCUMM_CHANGE_CAMERA,.field=SCUMM_CAMERA_POSITION_VARIABLE,.subject=2,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=position_before,.after_signed=position_after};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);}
 for(unsigned n=0;n<camera->delta_count;n++){
  const ScummCameraDelta *d=&camera->deltas[n];ScummChange v={.domain=SCUMM_CHANGE_CAMERA,.field=d->field,.value_kind=d->field<=3?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};
  if(v.value_kind==SCUMM_VALUE_SIGNED){v.before_signed=d->before;v.after_signed=d->after;}else{v.before=(uint32_t)d->before;v.after=(uint32_t)d->after;}
  g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);
 }
 if(camera->before.generation!=camera->after.generation){ScummChange v={.domain=SCUMM_CHANGE_CAMERA,.field=SCUMM_CAMERA_GENERATION,.before=camera->before.generation,.after=camera->after.generation};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);}
 if(old_start!=new_start){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_SCREEN_START,.before=old_start,.after=new_start};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);}
 if(old_end!=new_end){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_SCREEN_END,.before=old_end,.after=new_end};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);}
 if(ui_before!=ui_after){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_GENERATION,.before=ui_before,.after=ui_after};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&batch,&v);}
 transfer(cpu,&batch.transfer);event->journal.capacity=cpu->trace->capacity;event->journal.generation=cpu->trace->control_generation;
 scumm_txn_commit(&event->journal,&batch);
}
void scumm_event3_legacy_capture(ScummCPU *cpu,const ScummEvent *capture)
{
 ScummEvent3 *e=cpu->event3;if(!e||!e->batch.mask||!capture||!capture->size)return;
 ScummTxnIdentity *id=&e->batch.identity;id->has_decoded=1;id->decoded=capture->insn;
 id->resolved_count=capture->insn.count;
 for(unsigned i=0;i<id->resolved_count;i++)id->resolved[i]=capture->resolved[i];
 id->has_destination=capture->has_destination;id->destination=capture->destination;
 id->destination_before=capture->destination_before;id->destination_after=capture->destination_after;
 id->branch_taken=capture->branch_taken;

 if(capture->has_destination){
  unsigned count=capture->insn.op==S_RANGE?capture->insn.arg[1].value:1;
  id->write_count=count;
  for(unsigned n=0;n<count;n++){
   unsigned index=capture->destination+n;
   id->writes[n]=(ScummTxnWrite){index,capture->insn.op==S_RANGE?e->legacy_range_before[index]:capture->destination_before,
                                cpu->env.state.vars[index]};
  }
 }
}
static void capture_costume_resource(ScummTxnBatch *batch,const ScummFullCapture *capture)
{
 if(!capture->costume_resource_loaded)return;
 ScummChange value={.domain=SCUMM_CHANGE_RESOURCE,.field=SCUMM_RESOURCE_FULL_RESIDENT,
  .subject=capture->costume_resource_logical_id,.source_id=capture->costume_resource_id,.before=0,.after=1};
 g_strlcpy(value.source_sha256,capture->costume_resource_sha256,sizeof(value.source_sha256));
 scumm_txn_change(batch,&value);
}
static void capture_costume_trace(ScummCPU *cpu,ScummEvent3 *event,const ScummFullCapture *capture,
                                  const ActorCostumeDecodeTrace *trace,bool direction)
{
 const ActorCostumeLive *a=&trace->before,*z=&trace->after;unsigned actor=capture->costume_actor;
 uint32_t source=capture->costume_resource_id;const char *hash=capture->costume_resource_sha256;
 uint16_t stopped=a->data.stopped;
 if(direction)costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_FRAME_BYTE,actor,a->frame_byte,z->frame_byte,source,hash);
 for(unsigned n=0;n<16;n++){
  unsigned subject=(actor<<8)|n;uint16_t bit=(uint16_t)(1u<<n),next=(stopped&~bit)|(z->data.stopped&bit);
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_STOPPED,actor,stopped,next,source,hash);stopped=next;
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_ANIM_TYPE,subject,a->data.anim_type[n],z->data.anim_type[n],source,hash);
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_CURRENT,subject,a->data.current[n],z->data.current[n],source,hash);
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_START,subject,a->data.start[n],z->data.start[n],source,hash);
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_END,subject,a->data.end[n],z->data.end[n],source,hash);
  costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_FRAME,subject,a->data.frame[n],z->data.frame[n],source,hash);
 }
 if(!direction)costume_change(cpu,&event->batch,SCUMM_ACTOR_COSTUME_FRAME_BYTE,actor,a->frame_byte,z->frame_byte,source,hash);
}
static void capture_costume(ScummCPU *cpu,ScummEvent3 *event,const ScummFullCapture *capture)
{
 if(!capture->has_costume_change || !(event->batch.mask&SCUMM_OBS_SCENE))return;
 const ActorCostumeLive *a=&capture->costume_state_before,*z=&capture->costume_state_after;
 unsigned actor=capture->costume_actor;uint32_t source=capture->costume_resource_id;const char *hash=capture->costume_resource_sha256;
#define COSTUME(field,before,after) costume_change(cpu,&event->batch,field,actor,before,after,source,hash)
 if(capture->costume_kind==0){
  COSTUME(SCUMM_ACTOR_COSTUME_NEEDS_INIT,a->data.needs_init,z->data.needs_init);
  COSTUME(SCUMM_ACTOR_COSTUME,capture->costume_before,capture->costume_after);
  COSTUME(SCUMM_ACTOR_COSTUME_ANIM_COUNTER,a->data.anim_counter,z->data.anim_counter);
  COSTUME(SCUMM_ACTOR_COSTUME_SOUND_COUNTER,a->data.sound_counter,z->data.sound_counter);
  COSTUME(SCUMM_ACTOR_COSTUME_SOUND_POS,a->data.sound_pos,z->data.sound_pos);
  COSTUME(SCUMM_ACTOR_COSTUME_STOPPED,a->data.stopped,z->data.stopped);
  for(unsigned field=0;field<5;field++)for(unsigned n=0;n<16;n++){
   unsigned subject=(actor<<8)|n;unsigned before,after,id;
   if(field==0){id=SCUMM_ACTOR_COSTUME_ANIM_TYPE;before=a->data.anim_type[n];after=z->data.anim_type[n];}
   else if(field==1){id=SCUMM_ACTOR_COSTUME_CURRENT;before=a->data.current[n];after=z->data.current[n];}
   else if(field==2){id=SCUMM_ACTOR_COSTUME_START;before=a->data.start[n];after=z->data.start[n];}
   else if(field==3){id=SCUMM_ACTOR_COSTUME_END;before=a->data.end[n];after=z->data.end[n];}
   else{id=SCUMM_ACTOR_COSTUME_FRAME;before=a->data.frame[n];after=z->data.frame[n];}
   costume_change(cpu,&event->batch,id,subject,before,after,source,hash);
  }
  for(unsigned n=0;n<16;n++)costume_change(cpu,&event->batch,SCUMM_ACTOR_FULL_PALETTE,(actor<<8)|n,capture->costume_palette_before[n],capture->costume_palette_after[n],source,hash);
 }else{
  if(capture->costume_kind==1){
   COSTUME(SCUMM_ACTOR_COSTUME_ANIM_PROGRESS,a->anim_progress,z->anim_progress);
   COSTUME(SCUMM_ACTOR_NEED_REDRAW,capture->costume_redraw_before,capture->costume_redraw_after);
   COSTUME(SCUMM_ACTOR_COSTUME_ANIM_COUNTER,a->data.anim_counter,z->data.anim_counter);
  }
  capture_costume_resource(&event->batch,capture);
  for(unsigned n=0;n<capture->costume_trace_count;n++)capture_costume_trace(cpu,event,capture,&capture->costume_trace[n],capture->costume_kind==2);
  if(capture->costume_kind==2)COSTUME(SCUMM_ACTOR_NEED_REDRAW,capture->costume_redraw_before,capture->costume_redraw_after);
 }
#undef COSTUME
}
static bool narrator_digest(const uint8_t *bytes,size_t size,char out[65],void *opaque)
{
 (void)opaque;g_autofree char *hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 if(!hash)return false;memcpy(out,hash,65);return true;
}
static bool verb_cpu_validate_post(const VerbComplementPlan *p,void *opaque)
{return p && verb_complement_cpu_validate(&p->request,opaque);}
void scumm_event3_full_capture(ScummCPU *cpu,const ScummFullCapture *capture)
{
 ScummEvent3 *e=cpu->event3;if(!e || !e->batch.mask || !capture)return;
 ScummTxnIdentity *id=&e->batch.identity;id->has_decoded=1;id->decoded=capture->insn;id->resolved_count=capture->resolved_count;
 memcpy(id->resolved,capture->resolved,sizeof(id->resolved));
 id->has_destination=capture->has_destination;id->destination=capture->destination;
 id->destination_before=capture->before;id->destination_after=capture->after;
 id->write_count=capture->write_count;memcpy(id->writes,capture->writes,sizeof(id->writes));
 id->implicit_write_count=capture->implicit_write_count;memcpy(id->implicit_writes,capture->implicit_writes,sizeof(id->implicit_writes));
 id->branch_taken=capture->branch_taken;
 if(capture->has_room_start_change){
  const RoomContinuationIdentity *p=&capture->room_start_identity;
  id->phase=SCUMM_TXN_PARTIAL;id->operation_id=p->id;
  id->next_pc=p->parent_pc; /* START is committed, but LOADROOM has not retired. */
  id->transition_epoch=p->epoch;id->transition_id=p->id;
  if(e->batch.mask&SCUMM_OBS_SCENE &&
     (!cpu->full.room_continuation.active||cpu->full.room_continuation.phase!=ROOM_CONT_EXIT||
      cpu->full.room_continuation.parent.id!=p->id||
      !room_start_events(&e->batch,&capture->room_start_change,p,cpu->full.dialog_context,
                         &cpu->full.audio_talk,cpu->full.room_owned_context)))e->journal.exhausted=true;
 }
 if(capture->has_box_flags_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const BoxFlagsPlan *p=&capture->box_flags_change;ActorGeometryContext *g=cpu->full.geometry_context;const FullResourceEntry *room=NULL;
  if(g && cpu->full.resource_context_enabled)for(size_t n=0;n<cpu->full.resource_runtime.catalog.entry_count;n++)if(cpu->full.resource_entries[n].kind==FULL_RESOURCE_ROOM&&cpu->full.resource_entries[n].id==g->resource_id){room=&cpu->full.resource_entries[n];break;}
  BoxFlagsCpuCallsite live={.full=&cpu->full,.cpu=&cpu->env.state,.code=scumm_active_code(cpu),.size=cpu->env.code_size,.version=cpu->env.version,.dialect=cpu->env.dialect,.retired=capture->box_flags_before_retired,.postcommit=true};
  if(!box_flags_events(&e->batch,g,&cpu->full.actor.state,room,p,box_flags_cpu_validate,&live,cpu->full.geometry_verify,NULL))e->journal.exhausted=true;
 }
 if(capture->has_v0_bits_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const V0BitsPlan *p=&capture->v0_bits_change;const V0BitsContext *bits=cpu->full.v0_bits_context;
  V0BitsCpuCallsite live={.full=&cpu->full,.cpu=&cpu->env.state,.code=scumm_active_code(cpu),.size=cpu->env.code_size,.retired=capture->v0_bits_before_retired,.postcommit=true};
  if(!v0_bits_events(&e->batch,bits,p,v0_bits_cpu_validate,&live))e->journal.exhausted=true;
 }
 if(capture->has_verb_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const VerbComplementPlan *p=&capture->verb_change;const VerbEventsBefore *before=capture->verb_before;
  VerbComplementCpuCallsite live={.full=&cpu->full,.cpu=&cpu->env.state,.code=scumm_active_code(cpu),.size=cpu->env.code_size,.version=cpu->env.version,.dialect=cpu->env.dialect,.postcommit=true,.before_retired=before?before->retired:0};
  if(capture->verb_observer_exhausted||!before||e->batch.identity.pc!=p->request.insn.pc||e->batch.identity.source_id!=p->request.view_id||e->batch.identity.slot!=p->request.slot||e->batch.identity.slot_generation!=p->request.slot_generation||memcmp(e->batch.identity.code_sha256,p->request.code_sha256,65)||
     !verb_events(&e->batch,cpu->full.verb_complement,&before->complement,p,verb_cpu_validate_post,&live))e->journal.exhausted=true;
 }
 if(capture->has_camera_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ScummCameraResult *c=&capture->camera_change;
  for(unsigned n=0;n<c->delta_count;n++){
   const ScummCameraDelta *d=&c->deltas[n];if(capture->camera_follow && d->field==SCUMM_CAMERA_MOVING_TO_ACTOR)continue;ScummChange value={.domain=SCUMM_CHANGE_CAMERA,.field=d->field,.subject=0,
    .value_kind=(d->field<=3)?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};
   if(value.value_kind==SCUMM_VALUE_SIGNED){value.before_signed=d->before;value.after_signed=d->after;}
   else{value.before=(uint32_t)d->before;value.after=(uint32_t)d->after;}
   g_strlcpy(value.source_sha256,cpu->full_catalog_sha256,sizeof(value.source_sha256));scumm_txn_change(&e->batch,&value);
  }
  if(capture->camera_follow){
   for(unsigned n=1;n<256;n++)if(capture->follow_redraw_changed[n]){
    ScummChange v={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_NEED_REDRAW,.subject=n,.before=0,.after=1};
    g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);
   }
   if(capture->follow_mouse_before!=capture->follow_mouse_after){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_MOUSE_OVER,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=capture->follow_mouse_before,.after_signed=capture->follow_mouse_after};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);}
   if(capture->follow_ui_generation_before!=capture->follow_ui_generation_after){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_GENERATION,.before=capture->follow_ui_generation_before,.after=capture->follow_ui_generation_after};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);}
   for(unsigned n=0;n<c->delta_count;n++)if(c->deltas[n].field==SCUMM_CAMERA_MOVING_TO_ACTOR){const ScummCameraDelta *d=&c->deltas[n];ScummChange v={.domain=SCUMM_CHANGE_CAMERA,.field=d->field,.before=(uint32_t)d->before,.after=(uint32_t)d->after};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);}
  }
  if(c->before.generation!=c->after.generation){ScummChange value={.domain=SCUMM_CHANGE_CAMERA,.field=SCUMM_CAMERA_GENERATION,
    .before=c->before.generation,.after=c->after.generation};g_strlcpy(value.source_sha256,cpu->full_catalog_sha256,sizeof(value.source_sha256));scumm_txn_change(&e->batch,&value);}
  for(unsigned n=0;n<capture->implicit_write_count;n++){
   const ScummTxnWrite *w=&capture->implicit_writes[n];if(w->before==w->after)continue;
   ScummChange value={.domain=SCUMM_CHANGE_CAMERA,.field=n?SCUMM_CAMERA_MAX_VARIABLE:SCUMM_CAMERA_MIN_VARIABLE,
    .subject=w->index,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=w->before,.after_signed=w->after};
   g_strlcpy(value.source_sha256,cpu->full_catalog_sha256,sizeof(value.source_sha256));scumm_txn_change(&e->batch,&value);
  }
 }
 if(capture->has_audio_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!audio_events_stage(&e->batch,&capture->audio_before,&capture->audio_after,&capture->audio_change,cpu->full_catalog_sha256))
   e->journal.exhausted=true; /* Observer evidence is incomplete; guest state is unaffected. */
 }
 if(capture->narrator_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!narrator_events_stage(&e->batch,capture->narrator_change,cpu->full_catalog_sha256,narrator_digest,NULL))
   e->journal.exhausted=true; /* Observer evidence incomplete; guest remains committed. */
 }
 if(capture->has_text_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const TextPrintState *a=&capture->text_change.before,*z=&capture->text_change.after;
#define TEXT_SCALAR(f,member) do { if(a->member!=z->member){ScummChange v={.domain=SCUMM_CHANGE_TEXT,.field=f,.before=a->member,.after=z->member};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);} } while(0)
#define TEXT_SIGNED(f,member) do { if(a->member!=z->member){ScummChange v={.domain=SCUMM_CHANGE_TEXT,.field=f,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=a->member,.after_signed=z->member};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);} } while(0)
  TEXT_SCALAR(SCUMM_TEXT_ACTOR,actor_to_print);TEXT_SIGNED(SCUMM_TEXT_X,xpos);TEXT_SIGNED(SCUMM_TEXT_Y,ypos);TEXT_SIGNED(SCUMM_TEXT_RIGHT,right);
  TEXT_SCALAR(SCUMM_TEXT_CENTER,center);TEXT_SCALAR(SCUMM_TEXT_OVERHEAD,overhead);
#undef TEXT_SCALAR
#undef TEXT_SIGNED
  if(memcmp(a->charset,z->charset,sizeof a->charset)||a->has_source!=z->has_source||
     (z->has_source&&(!a->has_source||a->source.id!=z->source.id||a->instruction_pc!=z->instruction_pc||
       a->text_start!=z->text_start||a->text_size!=z->text_size||a->source_slot!=z->source_slot||
       a->source_slot_generation!=z->source_slot_generation||memcmp(a->source.code_sha256,z->source.code_sha256,65)))){
   ScummChange v={.domain=SCUMM_CHANGE_TEXT,.field=SCUMM_TEXT_CHARSET,.value_kind=SCUMM_VALUE_SPAN,
    .source_id=z->source.id,.after_source_id=z->source.id,.after_span=z->text_start,.after_size=z->text_size,
    .after_text_slot=z->source_slot,.after_text_slot_generation=z->source_slot_generation};
   g_strlcpy(v.source_sha256,z->source.code_sha256,65);g_strlcpy(v.after_source_sha256,z->source.code_sha256,65);
   if(a->has_source){v.before_source_id=a->source.id;v.before_span=a->text_start;v.before_size=a->text_size;v.before_text_slot=a->source_slot;v.before_text_slot_generation=a->source_slot_generation;g_strlcpy(v.before_source_sha256,a->source.code_sha256,65);}
   g_autofree char *before=g_compute_checksum_for_data(G_CHECKSUM_SHA256,a->charset,sizeof a->charset);
   g_autofree char *after=g_compute_checksum_for_data(G_CHECKSUM_SHA256,z->charset,sizeof z->charset);
   g_strlcpy(v.before_content_sha256,before,65);g_strlcpy(v.after_content_sha256,after,65);scumm_txn_change(&e->batch,&v);
  }
  if(a->generation!=z->generation){ScummChange v={.domain=SCUMM_CHANGE_TEXT,.field=SCUMM_TEXT_GENERATION,.before=a->generation,.after=z->generation};g_strlcpy(v.source_sha256,cpu->full_catalog_sha256,65);scumm_txn_change(&e->batch,&v);}
 }
 if(capture->has_room_same_load_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!room_same_load_events(&e->batch,cpu->full.room_owned_context,&capture->room_same_load_change))e->journal.exhausted=true;
 }
 if(capture->has_room_color_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!room_color_events(&e->batch,cpu->full.room_owned_context,&capture->room_color_change))e->journal.exhausted=true;
 }
 if(capture->intrinsic_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!object_visual_intrinsic_events(&e->batch,capture->intrinsic_change,cpu->full_catalog_sha256))e->journal.exhausted=true;
 }
 if(capture->has_inventory_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ObjectInventoryHeadlessStage *stage=&capture->inventory_change;g_autofree char *copy_hash=NULL;
  if(stage->operation==OI_PICKUP)copy_hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,stage->object_stage.inventory_copy,stage->object_stage.inventory_copy_size);
  if(!object_inventory_events(&e->batch,stage,cpu->full.object_context,&cpu->full.ui_context->ui,cpu->full_catalog_sha256,copy_hash))e->journal.exhausted=true;
 }
 if(capture->has_object_context_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ObjectContextChange *v=&capture->object_context_change;
  ScummChange change={.domain=SCUMM_CHANGE_OBJECT,.field=SCUMM_OBJECT_PREPOSITION,.subject=v->subject,
   .source_id=(uint32_t)v->source_view_id,.before=v->before,.after=v->after,.has_object_target=true,
   .object_copy_kind=v->copy_kind,.object_slot=v->slot,.object_source_local_slot=v->source_local_slot,
   .object_source_offset=v->source_offset,.object_source_size=v->source_size,.object_source_generation=v->source_generation,
   .object_source_version=v->source_version,.object_source_dialect=v->source_dialect,.object_source_old_bundle=v->source_old_bundle};
  memcpy(change.source_sha256,v->source_sha256,65);scumm_txn_change(&e->batch,&change);
 }
 if(capture->has_v0_animate_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!actor_v0_animate_events(&e->batch,&capture->v0_animate_change,cpu->full_catalog_sha256,
     capture->v0_resource_view,capture->v0_resource_id,capture->v0_resource_sha256,capture->v0_resource_loaded))
   e->journal.exhausted=true; /* Observer evidence is incomplete; guest state is unaffected. */
 }
 if(capture->has_moving_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!actor_visible_moving_events(&e->batch,&capture->moving_change,capture->costume_actor,cpu->full_catalog_sha256,
     capture->moving_old_view,capture->moving_old_id,capture->moving_old_sha256,capture->moving_old_loaded,
     capture->moving_new_view,capture->moving_new_id,capture->moving_new_sha256,capture->moving_new_loaded))
   e->journal.exhausted=true; /* Observer evidence is incomplete; guest state is unaffected. */
 }
 if(capture->has_show_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  if(!actor_visible_events(&e->batch,&capture->show_change,capture->costume_actor,cpu->full_catalog_sha256,capture->show_resource_id,(0u<<16)|capture->show_resource_logical_id,capture->show_resource_sha256,capture->show_resource_loaded))
   e->journal.exhausted=true; /* Observer evidence is incomplete; guest state is unaffected. */
 }
 if(capture->has_visible_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  for(unsigned n=0;n<capture->visible_change.delta_count;n++){
   const ActorCostumeVisibleDelta *delta=&capture->visible_change.delta[n];
   costume_change(cpu,&e->batch,delta->field,delta->subject,delta->before,delta->after,0,cpu->full_catalog_sha256);
  }
 }


 if(capture->costume_before_actor)capture_costume(cpu,e,capture);
 if(capture->service_phase){
  id->next_pc=capture->insn.next;
  id->service_kind=1;id->service_id=capture->service_id;id->service_epoch=capture->service_epoch;
  id->service_max_signed=capture->service_max_signed;id->service_upper=capture->service_upper;id->service_reply=capture->service_reply;
  if(e->batch.mask&SCUMM_OBS_SCENE){
   ScummChange service={.domain=SCUMM_CHANGE_SERVICE,
    .field=capture->service_phase==1?SCUMM_SERVICE_REQUEST:SCUMM_SERVICE_REPLY,
    .subject=1,.after=capture->service_phase==1?capture->service_upper:capture->service_reply};
   scumm_txn_change(&e->batch,&service);
  }
 }
 if(capture->has_name_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ActorNameEntry *before=&capture->name_before,*after=&capture->name_after;
  ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_NAME_SPAN,.subject=capture->name_actor,
   .value_kind=SCUMM_VALUE_SPAN,.source_id=after->source.view_id,.before_source_id=before->present?before->source.view_id:0,
   .after_source_id=after->source.view_id,.before_span=before->start,.before_size=before->size,.after_span=after->start,.after_size=after->size};
  g_strlcpy(value.source_sha256,after->source.code_sha256,sizeof(value.source_sha256));
  if(before->present)g_strlcpy(value.before_source_sha256,before->source.code_sha256,sizeof(value.before_source_sha256));
  g_strlcpy(value.after_source_sha256,after->source.code_sha256,sizeof(value.after_source_sha256));
  scumm_txn_change(&e->batch,&value);
 }
 if(capture->has_elevation_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ActorQueryResult *p=&capture->elevation_change;
  if(p->before!=p->value){ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_ELEVATION,.subject=capture->elevation_actor,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=p->before,.after_signed=p->value};g_strlcpy(value.source_sha256,cpu->full_catalog_sha256,sizeof(value.source_sha256));scumm_txn_change(&e->batch,&value);}
  if(p->redraw_before!=p->redraw_after){ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_NEED_REDRAW,.subject=capture->elevation_actor,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=p->redraw_before,.after_signed=p->redraw_after};g_strlcpy(value.source_sha256,cpu->full_catalog_sha256,sizeof(value.source_sha256));scumm_txn_change(&e->batch,&value);}
 }
 if(capture->has_palette_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ActorPaletteResult *p=&capture->palette_change;
  if(p->before!=p->after){ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_FULL_PALETTE,.subject=(uint32_t)p->actor_id*256+p->index,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=p->before,.after_signed=p->after};scumm_txn_change(&e->batch,&value);}
  if(p->redraw_before!=p->redraw_after){ScummChange value={.domain=SCUMM_CHANGE_ACTOR,.field=SCUMM_ACTOR_NEED_REDRAW,.subject=p->actor_id,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=p->redraw_before,.after_signed=p->redraw_after};scumm_txn_change(&e->batch,&value);}
 }
 if(capture->has_actor_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  static const unsigned fields[]={SCUMM_ACTOR_SOUND,SCUMM_ACTOR_TALK_COLOR,SCUMM_ACTOR_DEFAULT_TALK_COLOR,
   SCUMM_ACTOR_ANIM_REPEAT,SCUMM_ACTOR_SPEAKING,SCUMM_ACTOR_X,SCUMM_ACTOR_Y,SCUMM_ACTOR_DIRECTION,
   SCUMM_ACTOR_TARGET_FACING,SCUMM_ACTOR_MOVING,SCUMM_ACTOR_NEED_REDRAW,SCUMM_ACTOR_EGO_POSITIONED,
   SCUMM_ACTOR_WALK_DEST_X,SCUMM_ACTOR_WALK_DEST_Y,SCUMM_ACTOR_WALK_DEST_BOX,SCUMM_ACTOR_WALK_DEST_DIR,
   SCUMM_ACTOR_WALK_POINT3_X,SCUMM_ACTOR_WALK_CURRENT_BOX};
  for(unsigned n=0;n<capture->actor_change.delta_count;n++){
   const ActorLogicDelta *d=&capture->actor_change.delta[n];
   if((unsigned)d->field>=G_N_ELEMENTS(fields))continue;
   ScummChange change={.domain=SCUMM_CHANGE_ACTOR,.field=fields[d->field],.subject=d->actor_id,
                       .value_kind=SCUMM_VALUE_SIGNED,.before_signed=d->before,.after_signed=d->after};
   scumm_txn_change(&e->batch,&change);
  }
 }
 if(!capture->costume_before_actor)capture_costume(cpu,e,capture);

 if(capture->has_object_change && (e->batch.mask&SCUMM_OBS_SCENE)){
  const ObjectLogicDelta *d=&capture->object_change;
  ScummChange change={.domain=SCUMM_CHANGE_OBJECT,.field=SCUMM_OBJECT_STATE,
                      .subject=d->logical_id,.before=d->before,.after=d->after};
  scumm_txn_change(&e->batch,&change);
 }
}
void scumm_event3_finish(ScummCPU *cpu,bool retired,unsigned boundary,uint32_t next_pc)
{
 ScummEvent3 *e=cpu->event3;if(!e || !e->batch.mask)return;
 e->batch.identity.phase=retired?SCUMM_TXN_RETIRED:SCUMM_TXN_PARTIAL;
 if(cpu->env.full_mode && cpu->full_capture.service_phase==1 && !retired)e->batch.identity.phase=SCUMM_TXN_REQUEST;
 if(cpu->env.full_mode && cpu->full_capture.service_phase==2 && retired)e->batch.identity.phase=SCUMM_TXN_COMPLETION;
 e->batch.identity.retired=cpu->env.state.retired;
 if(retired)e->batch.identity.next_pc=next_pc;
 if(e->batch.mask&SCUMM_OBS_SCENE)collect_scene(cpu,boundary);
 transfer(cpu,&e->batch.transfer);
 e->journal.capacity=cpu->trace->capacity;e->journal.generation=cpu->trace->control_generation;
 /* Journal exhaustion only qualifies evidence. Guest state has already committed. */
 scumm_txn_commit(&e->journal,&e->batch);e->batch.mask=0;
}
bool scumm_event3_can_clear(const ScummCPU *cpu){return !cpu->event3 || cpu->event3->journal.epoch!=UINT64_MAX;}
void scumm_event3_clear(ScummCPU *cpu){if(cpu->event3)scumm_txn_clear(&cpu->event3->journal);}
size_t scumm_event3_count(const ScummCPU *cpu){return cpu->event3?cpu->event3->journal.count:0;}
static void json_hex(GString *json,const uint8_t *bytes,unsigned size)
{
 g_string_append_c(json,'"');for(unsigned i=0;i<size;i++)g_string_append_printf(json,"%02x",bytes[i]);g_string_append_c(json,'"');
}
char *scumm_event3_json(ScummCPU *cpu)
{
 ScummEvent3 *e=cpu->event3;GString *j=g_string_new(NULL);
 if(!e){g_string_append(j,"{\"schema\":\"fdisbull-scumm-events-3\",\"enabled\":false}");return g_string_free(j,false);}
 ScummTxnJournal *t=&e->journal;
 g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-events-3\",\"enabled\":%s,\"coverage\":\"partial\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"mask\":%u,\"capacity\":%zu,\"count\":%zu,\"sequence\":%" PRIu64 ",\"eligible\":[%" PRIu64 ",%" PRIu64 "],\"stored\":[%" PRIu64 ",%" PRIu64 "],\"dropped\":[%" PRIu64 ",%" PRIu64 "],\"exhausted\":%s,\"records\":[",cpu->env.events3?"true":"false",t->epoch,cpu->trace->control_generation,cpu->env.mask,t->capacity,t->count,t->sequence,t->eligible[0],t->eligible[1],t->stored[0],t->stored[1],t->dropped[0],t->dropped[1],t->exhausted?"true":"false");
 static const char *const domains[]={"actor","object","room","resource","slot","verb","control","text","audio","service","camera","ui","dialog","text_ui","audio_talk","bitvars","geometry"};
 for(size_t i=0;i<t->count;i++){
  ScummTxnRecord *r=&t->records[i];ScummTxnIdentity *x=&r->identity;ScummTxnTransfer *v=&r->transfer;
  g_string_append_printf(j,"%s{\"sequence\":%" PRIu64 ",\"channel\":%u,\"selected_mask\":%u,\"scene_ordinal\":%u,\"scene_total\":%" PRIu64 ",\"scene_staged\":%" PRIu64 ",\"scene_stored\":%" PRIu64 ",\"scene_truncated\":%s,\"generation\":%" PRIu64 ",\"phase\":%u,\"operation_id\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"tick\":%" PRIu64 ",\"source\":{\"version\":%u,\"dialect\":\"%s\",\"kind\":%u,\"id\":%u,\"resource_kind\":%u,\"resource_id\":%u,\"resource_sha256\":\"%s\",\"body_offset\":%u,\"body_size\":%u,\"code_sha256\":\"%s\"},\"slot\":%u,\"slot_generation\":%" PRIu64 ",\"pc\":%u,\"next_pc\":%u",i?",":"",r->sequence,r->channel,r->selected_mask,r->scene_ordinal,r->scene_total,r->scene_staged,r->scene_stored,r->scene_truncated?"true":"false",r->generation,x->phase,x->operation_id,x->retired,x->tick,cpu->env.version,cpu->env.full_mode?(cpu->env.dialect==SCUMM_DIALECT_NES?"nes":cpu->env.dialect==SCUMM_DIALECT_C64?"c64":"classic"):"classic",x->source_kind,x->source_id,x->resource_kind,x->resource_id,x->resource_sha256,x->body_offset,x->body_size,x->code_sha256,x->slot,x->slot_generation,x->pc,x->next_pc);
  if(x->transition_id)g_string_append_printf(j,",\"transition\":{\"epoch\":%" PRIu64 ",\"id\":%" PRIu64 ",\"phase\":\"start\"}",x->transition_epoch,x->transition_id);
  if(x->phase==SCUMM_TXN_CLOCK){
   g_string_append_printf(j,",\"clock_input\":{\"epoch\":%" PRIu64 ",\"id\":%" PRIu64 ",\"delta\":%u}",x->clock_epoch,x->tick,x->clock_delta);
  }else if(x->phase==SCUMM_TXN_INPUT){
   g_string_append_printf(j,",\"camera_frame\":{\"epoch\":%" PRIu64 ",\"id\":%" PRIu64 "}",x->clock_epoch,x->tick);
  }else{
  g_string_append_printf(j,",\"opcode\":%u,\"bytes\":",x->opcode);
  if(x->size<=SCUMM_INSN_MAX)json_hex(j,x->bytes,x->size);
  else{
   const ScummCodeView *view=scumm_view_get(&cpu->full_registry,x->source_id);
   const uint8_t *bytes=NULL;
   g_assert(x->source_kind==3 && view && !strcmp(view->body_sha256,x->code_sha256) && scumm_view_read(view,x->pc,x->size,&bytes));
   json_hex(j,bytes,x->size);
  }
  if(x->has_decoded){
   ScummInsn *d=&x->decoded;
   g_string_append_printf(j,",\"decoded\":{\"op\":\"%s\",\"handler_id\":%u,\"handler\":\"%s\",\"size\":%u,\"next\":%u,\"branch\":%d,\"conditional\":%u,\"subop\":%u,\"payload_pc\":%u,\"payload_size\":%u,\"args\":[",scumm_op_name(d->op),d->handler_id,scumm_handler_name(d->handler_id),d->size,d->next,d->target,d->conditional,d->subop,d->payload_pc,d->payload_size);
   for(unsigned a=0;a<d->count;a++)g_string_append_printf(j,"%s[%u,%u,%u]",a?",":"",d->arg[a].kind,d->arg[a].value,d->arg[a].width);
   g_string_append(j,"]");
   if(cpu->env.full_mode)g_string_append_printf(j,",\"execution_support\":\"%s\"",scumm_full_execution_support_profile(cpu->env.version,cpu->env.dialect,d,cpu->full.scheduler_enabled,cpu->full.actor_enabled,cpu->full.resource_context_enabled,cpu->full.object_context!=NULL,cpu->full.audio_context!=NULL,cpu->full.camera_context!=NULL,cpu->full.room_owned_context!=NULL,cpu->full.verb_authority!=NULL,cpu->full.v0_bits_context!=NULL,cpu->full.geometry_context!=NULL));
   g_string_append_c(j,'}');
  }else g_string_append(j,",\"decoded\":null");
  g_string_append(j,",\"resolved_signed\":[");
  for(unsigned n=0;n<x->resolved_count;n++)g_string_append_printf(j,"%s%d",n?",":"",x->resolved[n]);
  g_string_append_printf(j,"],\"has_destination\":%s,\"destination\":%u,\"destination_before\":%d,\"destination_after\":%d,\"branch_taken\":%s",x->has_destination?"true":"false",x->destination,x->destination_before,x->destination_after,x->branch_taken?"true":"false");
  g_string_append(j,",\"writes\":[");
  for(unsigned w=0;w<x->write_count;w++)g_string_append_printf(j,"%s{\"index\":%u,\"before\":%d,\"after\":%d}",w?",":"",x->writes[w].index,x->writes[w].before,x->writes[w].after);
  g_string_append(j,"],\"implicit_writes\":[");
  for(unsigned w=0;w<x->implicit_write_count;w++)g_string_append_printf(j,"%s{\"index\":%u,\"before\":%d,\"after\":%d}",w?",":"",x->implicit_writes[w].index,x->implicit_writes[w].before,x->implicit_writes[w].after);
  g_string_append_c(j,']');
  }
  if(x->service_kind)g_string_append_printf(j,",\"service\":{\"kind\":\"random_number\",\"id\":%" PRIu64 ",\"epoch\":%" PRIu64 ",\"max_signed\":%d,\"upper_bound\":%u,\"has_reply\":%s,\"reply\":%u}",x->service_id,x->service_epoch,x->service_max_signed,x->service_upper,x->phase==SCUMM_TXN_COMPLETION?"true":"false",x->service_reply);
  g_string_append_printf(j,",\"transfer\":{\"has_active\":%s,\"active_kind\":%u,\"active_id\":%u,\"active_hash\":\"%s\",\"active_slot\":%u,\"active_generation\":%" PRIu64 ",\"active_pc\":%u,\"active_cpu_status\":%u,\"active_has_slot\":%s,\"active_slot_status\":%u,\"active_runnable\":%s,\"has_caller\":%s,\"caller_kind\":%u,\"caller_id\":%u,\"caller_hash\":\"%s\",\"caller_slot\":%u,\"caller_generation\":%" PRIu64 ",\"caller_pc\":%u}",v->has_active?"true":"false",v->active_source_kind,v->active_source_id,v->active_code_sha256,v->active_slot,v->active_generation,v->active_pc,v->active_cpu_status,v->active_has_slot?"true":"false",v->active_slot_status,v->active_runnable?"true":"false",v->has_caller?"true":"false",v->caller_source_kind,v->caller_source_id,v->caller_code_sha256,v->caller_slot,v->caller_generation,v->caller_pc);
  if(r->channel){
   ScummChange *ch=&r->change;
   g_string_append_printf(j,",\"change\":{\"domain\":\"%s\",\"field\":%u,\"subject\":%u,\"value_kind\":%u,\"before\":",ch->domain<G_N_ELEMENTS(domains)?domains[ch->domain]:"unknown",ch->field,ch->subject,ch->value_kind);
   if(ch->value_kind==SCUMM_VALUE_SIGNED)g_string_append_printf(j,"%" PRId64 ",\"after\":%" PRId64,ch->before_signed,ch->after_signed);
   else g_string_append_printf(j,"%" PRIu64 ",\"after\":%" PRIu64,ch->before,ch->after);
   g_string_append_printf(j,",\"source_id\":%u,\"source_sha256\":\"%s\",\"before_source_id\":%u,\"before_source_sha256\":\"%s\",\"after_source_id\":%u,\"after_source_sha256\":\"%s\",\"before_span\":%u,\"before_size\":%u,\"after_span\":%u,\"after_size\":%u",ch->source_id,ch->source_sha256,ch->before_source_id,ch->before_source_sha256,ch->after_source_id,ch->after_source_sha256,ch->before_span,ch->before_size,ch->after_span,ch->after_size);
   if(cpu->env.full_mode && cpu->full.verb_authority && ch->domain==SCUMM_CHANGE_VERB && ch->field==SCUMM_VERB_NAME_SPAN)g_string_append_printf(j,",\"before_verb_slot_generation\":%" PRIu64 ",\"after_verb_slot_generation\":%" PRIu64,ch->before_text_slot_generation,ch->after_text_slot_generation);
   if(ch->domain==SCUMM_CHANGE_TEXT && ch->field==SCUMM_TEXT_CHARSET)g_string_append_printf(j,",\"before_content_sha256\":\"%s\",\"after_content_sha256\":\"%s\",\"before_text_slot\":%u,\"after_text_slot\":%u,\"before_text_slot_generation\":%" PRIu64 ",\"after_text_slot_generation\":%" PRIu64,ch->before_content_sha256,ch->after_content_sha256,ch->before_text_slot,ch->after_text_slot,ch->before_text_slot_generation,ch->after_text_slot_generation);
   if(ch->has_object_target)g_string_append_printf(j,",\"object_target\":{\"copy_kind\":%u,\"slot\":%u,\"source_local_slot\":%u,\"source_offset\":%u,\"source_size\":%u,\"source_generation\":%" PRIu64 ",\"source_version\":%u,\"source_dialect\":%u,\"source_old_bundle\":%u}",ch->object_copy_kind,ch->object_slot,ch->object_source_local_slot,ch->object_source_offset,ch->object_source_size,ch->object_source_generation,ch->object_source_version,ch->object_source_dialect,ch->object_source_old_bundle);
   g_string_append_c(j,'}');
  }
  g_string_append_c(j,'}');
 }
 g_string_append(j,"]}");return g_string_free(j,false);
}
