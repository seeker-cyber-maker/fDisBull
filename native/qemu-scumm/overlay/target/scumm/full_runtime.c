/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_runtime.h"
#include "handler_registry.h"
#include "full_time_logic.h"
#include "actor_query.h"
#include "actor_costume_bridge.h"
#include "object_callsite.h"
#include "inventory_ui_logic.h"
#include "text_callsite.h"
#include "narrator_callsite.h"
#include "text_name_callsite.h"
#include "object_position_query.h"
#include "object_owner_query.h"
#include "actor_elevation_callsite.h"
#include "object_intrinsic_callsite.h"
#include "room_color_callsite.h"
#include "room_same_load_callsite.h"
#include "room_stop_talk_callsite.h"
#include "room_continuation_callsite.h"
#include "verb_complement_callsite.h"
#include "verb_declaration.h"
#include "v0_bitvars_callsite.h"
#include "set_box_flags_callsite.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>

static bool read_var(unsigned version,const ScummFullState *state,unsigned index,int32_t *value)
{
 if(index>=state->variable_count)return false;
 if(version && index>=14 && index<=16){
  int32_t indirect=state->vars[index];
  if(indirect<0 || (uint32_t)indirect>=state->variable_count)return false;
  index=(unsigned)indirect;
 }
 *value=state->vars[index];return true;
}
bool scumm_full_resolve(unsigned version,const ScummFullState *state,const ScummArg *arg,int32_t *value)
{
 if(arg->kind==S_VAR)return read_var(version,state,arg->value,value);
 if(arg->kind==S_DEST){if(arg->value>=state->variable_count)return false;*value=state->vars[arg->value];return true;}
 if(arg->kind!=S_IMM)return false;
 *value=arg->width==2 && version && arg->value>=0x8000?
        (int32_t)arg->value-65536:(int32_t)arg->value;
 return true;
}
/* The reference uses signed storage; two's-complement wrapping is this
 * runtime's explicit portable overflow policy, not an original-engine claim. */
static int32_t wrap32(uint32_t bits)
{
 return bits<=INT32_MAX?(int32_t)bits:-1-(int32_t)(UINT32_MAX-bits);
}
static int32_t write_value(const ScummFullState *state,unsigned index,int32_t value)
{
 if(state->cutscene_exit_key>=0 && index==(unsigned)state->cutscene_exit_key &&
    (value==4||value==13||value==64))return 27;
 return value;
}
/* Full signed VAR_EGO is compared against bounded actor IDs. Values outside
 * that range cannot match; retain the original value in vars and use a
 * nonmatching snapshot sentinel rather than narrowing it. */
static void refresh_ego(ScummFullState *full)
{
 if(!full->actor_enabled || full->actor_ego_var<0)return;
 int32_t value=full->vars[full->actor_ego_var];
 full->actor.state.ego_actor=(value>=0 && (uint32_t)value<full->actor.state.actor_count)?(uint16_t)value:UINT16_MAX;
}
typedef struct FullObjectOp { unsigned bit;bool write,set,zero_test; } FullObjectOp;
static bool object_handler(uint16_t handler,FullObjectOp *op)
{
 *op=(FullObjectOp){0};
 switch(handler){
 case SCUMM_HANDLER_O2_SETSTATELOCKED:op->bit=4;op->write=true;op->set=true;return true;
 case SCUMM_HANDLER_O2_SETSTATEUNLOCKED:op->bit=4;op->write=true;return true;
 case SCUMM_HANDLER_O2_SETSTATEUNTOUCHABLE:op->bit=2;op->write=true;op->set=true;return true;
 case SCUMM_HANDLER_O2_SETSTATETOUCHABLE:op->bit=2;op->write=true;return true;
 case SCUMM_HANDLER_O2_SETSTATEPICKUPABLE:op->bit=1;op->write=true;op->set=true;return true;
 case SCUMM_HANDLER_O2_SETSTATEUNPICKUPABLE:op->bit=1;op->write=true;return true;
 case SCUMM_HANDLER_O2_IFSTATEINTRINSICOFF:op->bit=8;op->zero_test=true;return true;
 case SCUMM_HANDLER_O2_IFSTATEINTRINSICON:op->bit=8;return true;
 case SCUMM_HANDLER_O2_IFSTATEUNLOCKED:op->bit=4;op->zero_test=true;return true;
 case SCUMM_HANDLER_O2_IFSTATELOCKED:op->bit=4;return true;
 case SCUMM_HANDLER_O2_IFSTATETOUCHABLE:op->bit=2;op->zero_test=true;return true;
 case SCUMM_HANDLER_O2_IFSTATEUNTOUCHABLE:op->bit=2;return true;
 case SCUMM_HANDLER_O2_IFSTATEUNPICKUPABLE:op->bit=1;op->zero_test=true;return true;
 case SCUMM_HANDLER_O2_IFSTATEPICKUPABLE:op->bit=1;return true;
 default:return false;
 }
}
bool scumm_full_object_access(uint16_t handler_id,bool *write)
{FullObjectOp op;if(!object_handler(handler_id,&op))return false;if(write)*write=op.write;return true;}
bool scumm_full_is_object_write(uint16_t handler_id)
{bool write=false;return scumm_full_object_access(handler_id,&write)&&write;}
bool scumm_full_is_service_handler(uint16_t handler_id)
{return handler_id==SCUMM_HANDLER_O5_GETRANDOMNR;}
static bool actor_query_op(uint16_t handler,ActorQueryOp *op)
{
 switch(handler){
 case SCUMM_HANDLER_O5_GETACTORCOSTUME:*op=AQ_COSTUME;return true;
 case SCUMM_HANDLER_O5_GETACTORFACING:*op=AQ_FACING;return true;
 case SCUMM_HANDLER_O5_GETACTORMOVING:case SCUMM_HANDLER_O_GETACTORMOVING:*op=AQ_MOVING;return true;
 case SCUMM_HANDLER_O5_GETACTORROOM:*op=AQ_ROOM;return true;
 case SCUMM_HANDLER_O2_GETACTORWALKBOX:*op=AQ_WALKBOX;return true;
 case SCUMM_HANDLER_O2_GETACTORX:*op=AQ_X;return true;
 case SCUMM_HANDLER_O2_GETACTORY:*op=AQ_Y;return true;
 default:return false;
 }
}
bool scumm_full_camera_environment(ScummFullState *full,unsigned version,unsigned dialect,
 bool require_room,ScummCameraEnvironment *env,ScummCameraActor actors[256])
{
 if(!full || !full->camera_context || !env || !actors || !full->vars ||
    !scumm_camera_context_validate(full->camera_context,full->variable_count))return false;
 const ScummCameraContext *context=full->camera_context;
 const ScummCameraProfile *profile=&context->profile;
 const ScummCameraBindings *bindings=&context->bindings;
 *env=(ScummCameraEnvironment){.version=version,.dialect=dialect,.state_context_known=true,
  .screen_width=profile->screen_width,.room_width=profile->room_width,.strip_count=profile->strip_count,
  .strip_count_known=profile->strip_count_known,.trigger_context_known=profile->trigger_known,
  .screen_start_strip_known=profile->strip_known,.snap_scroll=profile->snap_scroll,
  .variable_count_known=true,.variable_count=full->variable_count};
 if(bindings->minimum>=0){env->min_x_binding=env->min_x_known=true;env->min_x=full->vars[bindings->minimum];env->camera_min_var_binding=true;env->camera_min_variable=bindings->minimum;}
 if(bindings->maximum>=0){env->max_x_binding=env->max_x_known=true;env->max_x=full->vars[bindings->maximum];env->camera_max_var_binding=true;env->camera_max_variable=bindings->maximum;}
 if(bindings->position>=0){env->camera_pos_binding=true;env->camera_pos_variable=bindings->position;}
 if(bindings->fast>=0){env->fast_x_binding=env->fast_x_known=true;env->fast_x_value=full->vars[bindings->fast];}
 if(bindings->scroll_script>=0){env->scroll_script_binding=env->scroll_script_value_known=true;env->scroll_script_id=full->vars[bindings->scroll_script];}
 if(full->actor_enabled){
  ActorLogicState *state=&full->actor.state;
  if(state->actor_count>256 || (!state->actors && state->actor_count))return false;
  for(size_t n=0;n<state->actor_count;n++)actors[n]=(ScummCameraActor){.known=true,.valid=true,.id=n,.room=state->actors[n].room,.real_x=state->actors[n].x};
  env->actors=actors;env->actor_count=state->actor_count;env->actor_table_known=true;
  if(state->room_context_known){env->current_room_known=true;env->current_room=state->current_room;}
 }
 if(!require_room)return true;
 if(!profile->room_known || !env->current_room_known || env->current_room!=profile->room_id ||
    full->actor.state.room_generation!=profile->room_generation)return false;
 if(profile->room_id==0)return true;
 const ActorGeometryContext *g=full->geometry_context;const FullResourceEntry *room=NULL;
 if(g)for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++)if(full->resource_entries[n].kind==FULL_RESOURCE_ROOM && full->resource_entries[n].id==g->resource_id){room=&full->resource_entries[n];break;}
 return g && room && room->bytes && room->size>=6 && room->resident && full->geometry_verify &&
  room->identity.view_id==g->resource_view_id && room->identity.generation==g->resource_generation &&
  g->room==profile->room_id && g->room_generation==profile->room_generation &&
  full->actor.state.room_generation==g->room_generation &&
  profile->room_width==(int32_t)(room->bytes[4]|((uint16_t)room->bytes[5]<<8)) &&
  full->geometry_verify(room->bytes,room->size,g->resource_sha256,NULL);
}
static bool audio_handler(uint16_t handler,AudioLogicOp *op);
const char *scumm_full_execution_support_profile(unsigned version,unsigned dialect,const ScummInsn *insn,bool scheduler,bool actor_enabled,bool resource_context,bool object_context,bool audio_context,bool camera_context,bool room_context,bool verb_context,bool bitvars_context,bool geometry_context)
{
 if(version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS)return actor_enabled && resource_context && geometry_context?"conditional":"context_required";
 if(version==0 && dialect==FULL_RESOURCE_CLASSIC && (insn->handler_id==SCUMM_HANDLER_O_SETBITVAR||insn->handler_id==SCUMM_HANDLER_O_GETBITVAR))return bitvars_context?"conditional":"context_required";
 if(version>0 && dialect==FULL_RESOURCE_CLASSIC && insn->handler_id==SCUMM_HANDLER_O2_VERBOPS){
  if(insn->subop!=0 && insn->subop!=255)return "pending";
  return verb_context?"conditional":"context_required";
 }
 if(insn->handler_id==SCUMM_HANDLER_O5_GETOBJECTOWNER || insn->handler_id==SCUMM_HANDLER_O_GETOBJECTOWNER)return "conditional";
 if(version>0 && (insn->handler_id==SCUMM_HANDLER_O2_GETACTORELEVATION || insn->handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION))return actor_enabled?"conditional":"context_required";
 if(version>0 && (insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON || insn->handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF))return object_context?"conditional":"context_required";
 if(version>0 && insn->handler_id==SCUMM_HANDLER_O5_LOADROOM)return actor_enabled && room_context?"conditional":"context_required";
 if(version>0 && insn->handler_id==SCUMM_HANDLER_O2_ROOMOPS && insn->subop!=1){
  if(insn->subop!=2)return "implemented";
  return room_context?"conditional":"context_required";
 }
 if(scumm_full_is_camera_handler(insn))return camera_context?"conditional":"context_required";
 if(scumm_full_is_text_handler(insn->handler_id))return "conditional";
 if(version>0 && scumm_full_is_inventory_handler(insn->handler_id))
  return object_context || (insn->handler_id==SCUMM_HANDLER_O2_PICKUPOBJECT && insn->count && insn->arg[0].kind==S_VAR)?"conditional":"context_required";
 AudioLogicOp audio;if(audio_handler(insn->handler_id,&audio)){if(audio==AUDIO_IS_RUNNING && insn->count==2 && insn->arg[1].kind==S_IMM && !insn->arg[1].value)return "implemented";return audio_context?"conditional":"context_required";}
 if(insn->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION || insn->handler_id==SCUMM_HANDLER_O2_GETOBJPREPOSITION || insn->handler_id==SCUMM_HANDLER_O2_IFCLASSOFIS)return insn->handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION && dialect==FULL_RESOURCE_NES?"implemented":object_context?"conditional":"context_required";
 FullObjectOp object;ActorQueryOp query;
 if(scumm_full_resource_handler(version,insn->handler_id)){
  if(scumm_full_resource_static_noop(insn))return "implemented";
  if(insn->handler_id==FULL_RESOURCE_H_O2_ROUTINES && insn->count==2){
   unsigned op=insn->arg[1].value&15;
   if(op==1 && insn->arg[0].kind==S_VAR)return "conditional";
  }else if(version==0 && insn->handler_id>=FULL_RESOURCE_H_LOAD_COSTUME &&
            insn->handler_id<=FULL_RESOURCE_H_LOAD_SOUND && insn->handler_id!=122 && insn->count){
   if(insn->arg[0].kind==S_VAR)return "conditional";
  }
  return resource_context?"conditional":"context_required";
 }
 if(actor_query_op(insn->handler_id,&query)){
  if(query==AQ_X||query==AQ_Y){
   if(version>0&&insn->count>1&&insn->arg[1].kind==S_IMM&&insn->arg[1].value==0)return "implemented";
   if(!actor_enabled&&insn->count>1&&insn->arg[1].kind==S_VAR)return "conditional";
  }
  return actor_enabled?"conditional":"context_required";
 }
 if((insn->handler_id==SCUMM_HANDLER_O2_ACTOROPS && (insn->subop==1 || insn->subop==2 || insn->subop==3 || insn->subop==4 || insn->subop==5)) ||
    insn->handler_id==SCUMM_HANDLER_O2_WALKACTORTO || insn->handler_id==SCUMM_HANDLER_O2_PUTACTOR ||
    insn->handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR || insn->handler_id==SCUMM_HANDLER_O_ANIMATEACTOR)
  return actor_enabled?"conditional":"context_required";
 if(insn->op==S_START_SCRIPT||insn->op==S_STOP_SCRIPT||insn->op==S_CHAIN_SCRIPT||
    insn->handler_id==SCUMM_HANDLER_O5_ISSCRIPTRUNNING||insn->handler_id==SCUMM_HANDLER_O2_DELAY||
    insn->handler_id==SCUMM_HANDLER_O5_DELAYVARIABLE)return scheduler?"implemented":"context_required";
 if(scumm_full_is_service_handler(insn->handler_id))return "service";
 if(version>0 && object_handler(insn->handler_id,&object))return "implemented";
 switch(insn->op){
 case S_NOP:case S_STOP:case S_YIELD:case S_MOVE:case S_ADD:case S_SUB:case S_INC:case S_DEC:
 case S_MOVE_IND:case S_ADD_IND:case S_SUB_IND:case S_SET_BIT_VAR:case S_GET_BIT_VAR:case S_RANGE:
 case S_JUMP:case S_EQ:case S_NE:case S_ZERO:case S_NONZERO:case S_GE:case S_LE:case S_LT:case S_GT:
  return "implemented";
 default:return insn->fault==S_UNFRAMED?"unframed":"pending";
 }
}
const char *scumm_full_execution_support(unsigned version,const ScummInsn *insn,bool scheduler,bool actor_enabled,bool resource_context)
{return scumm_full_execution_support_profile(version,FULL_RESOURCE_CLASSIC,insn,scheduler,actor_enabled,resource_context,false,false,false,false,false,false,false);}
bool scumm_full_is_text_handler(uint16_t h)
{return h==SCUMM_HANDLER_O5_PRINT||h==SCUMM_HANDLER_O5_PRINTEGO||h==SCUMM_HANDLER_O_PRINT||h==SCUMM_HANDLER_O_PRINTEGO;}
bool scumm_full_is_inventory_handler(uint16_t handler)
{return handler==SCUMM_HANDLER_O2_SETOWNEROF || handler==SCUMM_HANDLER_O2_PICKUPOBJECT;}
bool scumm_full_is_camera_handler(const ScummInsn *i)
{return i->handler_id==SCUMM_HANDLER_O2_PANCAMERATO || i->handler_id==SCUMM_HANDLER_O2_SETCAMERAAT || i->handler_id==SCUMM_HANDLER_O5_ACTORFOLLOWCAMERA ||
 (i->handler_id==SCUMM_HANDLER_O2_ROOMOPS && i->subop==1);}
static bool audio_handler(uint16_t handler,AudioLogicOp *op)
{
 switch(handler){
 case SCUMM_HANDLER_O5_STARTSOUND:*op=AUDIO_START_SOUND;return true;
 case SCUMM_HANDLER_O5_STARTMUSIC:*op=AUDIO_START_MUSIC;return true;
 case SCUMM_HANDLER_O5_STOPSOUND:*op=AUDIO_STOP_SOUND;return true;
 case SCUMM_HANDLER_O5_STOPMUSIC:*op=AUDIO_STOP_ALL;return true;
 case SCUMM_HANDLER_O5_ISSOUNDRUNNING:*op=AUDIO_IS_RUNNING;return true;
 default:return false;
 }
}
bool scumm_full_is_audio_handler(uint16_t handler)
{AudioLogicOp op;return audio_handler(handler,&op);}
bool scumm_full_resource_handler(unsigned version, uint16_t handler)
{
 if (version == 1 || version == 2) return handler == FULL_RESOURCE_H_O2_ROUTINES;
 if (version != 0) return false;
 return (handler >= FULL_RESOURCE_H_LOAD_COSTUME && handler <= FULL_RESOURCE_H_LOCK_SOUND &&
         handler != 122) || (handler >= FULL_RESOURCE_H_UNLOCK_COSTUME && handler <= FULL_RESOURCE_H_UNLOCK_SOUND);
}
bool scumm_full_resource_static_noop(const ScummInsn *insn)
{
 if(insn->handler_id==FULL_RESOURCE_H_O2_ROUTINES && insn->count==2){
  unsigned selector=insn->arg[1].value,kind=selector>>4,op=selector&15;
  return !op || (kind!=2 && kind!=3 && kind!=5 && kind!=6) ||
         (op==1 && insn->arg[0].kind==S_IMM && !insn->arg[0].value);
 }
 return insn->handler_id>=FULL_RESOURCE_H_LOAD_COSTUME &&
        insn->handler_id<=FULL_RESOURCE_H_LOAD_SOUND && insn->handler_id!=122 &&
        insn->count && insn->arg[0].kind==S_IMM && !insn->arg[0].value;
}
bool scumm_full_decode(unsigned version,unsigned dialect,const uint8_t *code,size_t len,
                       uint32_t pc,const ScummFullState *full,ScummInsn *insn)
{
 if(!scumm_decode_profile(version,dialect,code,len,pc,insn))return false;
 if(insn->framing==S_FRAME_VALUE_DEPENDENT){
  int32_t selector;
  if(!scumm_full_resolve(version,full,&insn->arg[0],&selector)){insn->fault=S_BAD_VAR;return false;}
  return scumm_decode_resolve_frame(version,code,len,selector,insn);
 }
 return true;
}
static FullResourceEntry *costume_resource(const ScummFullState *full,uint16_t id)
{
 if(!full->resource_context_enabled)return NULL;
 for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++){
  FullResourceEntry *entry=&full->resource_entries[n];
  if(entry->kind==FULL_RESOURCE_COSTUME && entry->id==id)return entry;
 }
 return NULL;
}
static enum FullResourceStatus stage_costume_load(ScummFullState *full,FullResourceCatalog *catalog,
 unsigned version,uint16_t id,FullResourceEntry **entry)
{
 FullResourceRequest load={.version=version,.dialect=FULL_RESOURCE_CLASSIC,.op=version?FULL_RESOURCE_OP_ROUTINE:FULL_RESOURCE_OP_LOAD,.explicit_kind=FULL_RESOURCE_COSTUME,.subcommand=0x21,.resolved_id=id};
 FullResourceResult effect;*entry=NULL;
 FullResourceEntry *original=costume_resource(full,id);
 if(original){load.identity_is_bound=1;load.expected_identity=original->identity;}
 enum FullResourceStatus status=full_resource_apply(catalog,&load,&effect);full->resource_status=status;
 if(status==FULL_RESOURCE_OK || status==FULL_RESOURCE_ALREADY_RESIDENT)
  for(size_t n=0;n<catalog->entry_count;n++)if(catalog->entries[n].kind==FULL_RESOURCE_COSTUME && catalog->entries[n].id==id){*entry=&catalog->entries[n];break;}
 return status;
}
static bool resolve_costume_frame(const ScummFullState *full,unsigned actor,unsigned requested,unsigned *resolved)
{
 *resolved=requested;
 if(requested<56 || requested>60)return true;
 if(full->actor_redirect_frames){*resolved=full->actor_redirect_frames[(size_t)actor*5+requested-56];return true;}
 if(requested==58 && full->actor_stand_frames){*resolved=full->actor_stand_frames[actor];return true;}
 return false;
}
static void costume_request(ActorCostumeDecodeRequest *request,const ScummFullState *full,
                            unsigned version,unsigned actor,uint32_t frame,uint16_t facing,
                            const FullResourceEntry *resource,uint32_t pc)
{
 memset(request,0,sizeof(*request));request->source.kind=3;request->source.source_id=full->view_id;
 request->source.pc=pc;request->source.slot=full->active_slot;request->source.slot_generation=full->active_generation;
 memcpy(request->source.code_sha256,full->active_code_sha256,65);
 memcpy(request->source.catalog_sha256,full->actor.catalog_sha256,65);
 request->version=version;request->reset_epoch=full->actor.state.reset_epoch;
 request->actor_id=actor;request->actor_generation=full->actor.state.actors[actor].generation;
 request->costume_id=full->actor.state.actors[actor].costume;request->frame=frame;request->facing=facing;
 request->usemask=UINT16_MAX;request->old_bundle_no_new_costumes=true;
 if(resource){
  static const char hex[]="0123456789abcdef";request->resource_generation=resource->identity.generation;
  for(unsigned n=0;n<32;n++){request->resource_sha256[2*n]=hex[resource->identity.sha256[n]>>4];request->resource_sha256[2*n+1]=hex[resource->identity.sha256[n]&15];}
  request->resource_sha256[64]=0;
 }
}
static void capture_costume_result(ScummFullCapture *capture,const ScummFullState *full,
                                   unsigned actor,const ActorCostumeBridgeResult *result,
                                   const FullResourceEntry *resource,unsigned kind,bool loaded)
{
 if(!capture)return;
 capture->has_costume_change=true;capture->costume_kind=kind;capture->costume_before_actor=kind==1;capture->costume_actor=actor;
 capture->costume_resource_loaded=loaded;capture->costume_trace_count=result->trace_count;
 memcpy(capture->costume_trace,result->trace,sizeof(capture->costume_trace));
 capture->costume_before=result->costume_before;capture->costume_after=result->costume_after;
 capture->costume_redraw_before=result->redraw_before;capture->costume_redraw_after=result->redraw_after;
 capture->costume_state_before=result->before;capture->costume_state_after=result->after;
 memcpy(capture->costume_palette_before,full->actor_palette+(size_t)actor*256,sizeof(capture->costume_palette_before));
 memcpy(capture->costume_palette_after,capture->costume_palette_before,sizeof(capture->costume_palette_after));
 if(resource && resource->backing==FULL_RESOURCE_BACKING_AVAILABLE){
  capture->costume_resource_id=resource->identity.view_id;
  capture->costume_resource_logical_id=resource->id;
  memcpy(capture->costume_resource_sha256,result->request.resource_sha256,65);
 }
}
static ActorCostumeBridgeResult run_costume_provider(ScummFullState *full,
    const ActorCostumeDecodeRequest *request,FullResourceEntry *resource,
    bool direction,bool needs_resource,bool *loaded)
{
 FullResourceCatalog catalog;FullResourceRequest load={0};FullResourceResult effect;
 FullResourceEntry *input=resource;enum FullResourceStatus status=FULL_RESOURCE_OK;
 uint8_t prior_status=full->resource_status;
 *loaded=false;
 if(needs_resource){
  if(!full->resource_context_enabled){full->resource_status=FULL_RESOURCE_CATALOG_CONTEXT_MISSING;return (ActorCostumeBridgeResult){.status=ACB_NEED_RESOURCE};}
  size_t count=full->resource_runtime.catalog.entry_count;
  memcpy(full->resource_shadow,full->resource_entries,count*sizeof(*full->resource_shadow));
  catalog=full->resource_runtime.catalog;catalog.entries=full->resource_shadow;
  load.version=request->version;load.dialect=FULL_RESOURCE_CLASSIC;load.op=FULL_RESOURCE_OP_ROUTINE;
  load.subcommand=0x21;load.resolved_id=request->costume_id;
  if(resource){load.identity_is_bound=1;load.expected_identity=resource->identity;}
  status=full_resource_apply(&catalog,&load,&effect);full->resource_status=status;
  if(status!=FULL_RESOURCE_OK && status!=FULL_RESOURCE_ALREADY_RESIDENT)
   return (ActorCostumeBridgeResult){.status=ACB_NEED_RESOURCE};
  input=NULL;
  for(size_t n=0;n<count;n++)if(full->resource_shadow[n].kind==FULL_RESOURCE_COSTUME &&
      full->resource_shadow[n].id==request->costume_id){input=&full->resource_shadow[n];break;}
 }
 ActorCostumeBridgeResult result=direction?
  actor_costume_direction(&full->actor.state,full->costume_context,request,input,full->costume_verify,full->capture_scene):
  actor_costume_start(&full->actor.state,full->costume_context,request,input,full->costume_verify,full->capture_scene,true);
 if(result.status==ACB_CHANGED && result.resource_used && status==FULL_RESOURCE_OK && resource){
  resource->resident=1;*loaded=true;
 }
 if(needs_resource && result.status!=ACB_CHANGED && result.status!=ACB_UNCHANGED)
  full->resource_status=prior_status;
 return result;
}
bool scumm_full_execute(unsigned version,unsigned dialect,const uint8_t *code,size_t len,
                        ScummState *cpu,ScummFullState *full,ScummFullCapture *capture)
{
 ScummInsn i;int32_t values[SCUMM_ARG_MAX]={0};unsigned dest=0;FullObjectOp object_op;ActorQueryOp query_op;
 bool cond=true,write=false,through_write=false;int32_t result=0;uint32_t next;
 unsigned range_count=0;int32_t range_values[255];
 if(capture)memset(capture,0,sizeof(*capture));
 if(!cpu||!full||!code||!full->vars||!full->variable_count||full->variable_count>65536)return false;
 if(cpu->status==S_PENDING){
  ScummFullPending *pending=&full->pending;
  if(!pending->active || pending->epoch!=full->service_epoch || pending->view_id!=full->view_id || pending->slot!=full->active_slot || pending->slot_generation!=full->active_generation ||
     pending->pc!=cpu->pc || pending->destination>=full->variable_count ||
     pending->pc>len || pending->decoded.size>len-pending->pc ||
     memcmp(code+pending->pc,pending->bytes,pending->decoded.size)){
   cpu->status=S_FAULT;cpu->fault=S_BAD_PC;return false;
  }
  if(!pending->reply_queued)return false;
  if(cpu->retired==UINT64_MAX){cpu->status=S_FAULT;cpu->fault=S_COUNTER_EXHAUSTED;return false;}
  unsigned index=pending->destination;int32_t result=write_value(full,index,wrap32(pending->reply));
  if(capture){
   capture->insn=pending->decoded;capture->resolved_count=2;
   capture->resolved[0]=full->vars[index];capture->resolved[1]=pending->max_signed;
   capture->has_destination=1;capture->destination=index;capture->before=full->vars[index];capture->after=result;
   capture->write_count=1;capture->writes[0]=(ScummTxnWrite){index,full->vars[index],result};
   capture->service_phase=2;capture->service_id=pending->id;capture->service_epoch=pending->epoch;
   capture->service_max_signed=pending->max_signed;capture->service_upper=pending->upper_bound;capture->service_reply=pending->reply;
  }
  full->vars[index]=result;refresh_ego(full);cpu->pc=pending->next_pc;cpu->retired++;cpu->status=S_RUNNING;
  memset(pending,0,sizeof(*pending));return true;
 }
 if(cpu->status==S_RETURN||cpu->status==S_FAULT||cpu->status==S_BLOCKED)return false;
 if(full->room_continuation.active){
  const RoomContinuationIdentity *parent=&full->room_continuation.parent;
  RoomContinuationCpu live={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect,.beginning=false};
  bool valid=full->active_slot==parent->parent_slot&&full->view_id==parent->parent_view&&cpu->pc==parent->parent_pc&&room_continuation_parent_valid(&full->room_continuation,room_continuation_cpu_verify,&live);
  full->room_load_blocked_reason=valid?3:5;full->room_load_target_known=true;full->room_load_target=parent->target;cpu->status=S_BLOCKED;cpu->fault_opcode=parent->opcode;return false;
 }
 full->box_flags_blocked_reason=0;full->v0_bits_blocked_reason=0;full->verb_blocked_reason=0;full->actor_blocked_reason=0;full->actor_pending_needs=0;full->object_blocked_reason=0;full->object_pending_needs=0;full->object_required_hooks=0;full->audio_blocked_reason=0;full->text_blocked_reason=0;full->position_blocked_reason=0;full->position_pending_needs=0;full->owner_query_blocked_reason=0;full->intrinsic_blocked_reason=0;full->intrinsic_pending_needs=0;full->room_color_blocked_reason=0;full->room_load_blocked_reason=0;full->room_load_target_known=false;full->room_load_target=0;full->room_stop_preflight=0;full->camera_blocked_reason=0;full->camera_pending_needs=0;full->camera_target_room=-1;
 if(!scumm_full_decode(version,dialect,code,len,cpu->pc,full,&i)){if(i.fault==S_UNFRAMED)goto blocked;goto fault;}
 bool object_supported=version>0 && object_handler(i.handler_id,&object_op);
 bool owner_query=i.handler_id==SCUMM_HANDLER_O5_GETOBJECTOWNER || i.handler_id==SCUMM_HANDLER_O_GETOBJECTOWNER;
 bool elevation_op=version>0 && (i.handler_id==SCUMM_HANDLER_O2_GETACTORELEVATION || i.handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION);
 bool intrinsic_op=version>0 && (i.handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON || i.handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICOFF);
 bool random_request=scumm_full_is_service_handler(i.handler_id);
 bool script_query=i.handler_id==SCUMM_HANDLER_O5_ISSCRIPTRUNNING && full->scheduler_enabled && full->lifecycle_prepared;
 bool delay=full->scheduler_enabled && (i.handler_id==SCUMM_HANDLER_O2_DELAY || i.handler_id==SCUMM_HANDLER_O5_DELAYVARIABLE);
 bool position_query=i.handler_id==SCUMM_HANDLER_O2_GETACTORX||i.handler_id==SCUMM_HANDLER_O2_GETACTORY;
 bool actor_query_supported=(full->actor_enabled||position_query) && actor_query_op(i.handler_id,&query_op);
 bool palette_op=full->actor_enabled && i.handler_id==SCUMM_HANDLER_O2_ACTOROPS && i.subop==2;
 bool name_op=full->actor_enabled && i.handler_id==SCUMM_HANDLER_O2_ACTOROPS && i.subop==3;
 bool costume_op=full->actor_enabled && i.handler_id==SCUMM_HANDLER_O2_ACTOROPS && i.subop==4;
 bool camera_supported=scumm_full_is_camera_handler(&i);
 bool room_ops=version>0 && i.handler_id==SCUMM_HANDLER_O2_ROOMOPS;
 bool room_load=version>0 && i.handler_id==SCUMM_HANDLER_O5_LOADROOM;
 bool verb_op=version>0 && dialect==SCUMM_DIALECT_CLASSIC && i.handler_id==SCUMM_HANDLER_O2_VERBOPS;
 bool box_flags=version>0 && dialect==SCUMM_DIALECT_CLASSIC && i.handler_id==SCUMM_HANDLER_O3_SETBOXFLAGS;
 bool v0_bits=version==0 && dialect==SCUMM_DIALECT_CLASSIC && (i.handler_id==SCUMM_HANDLER_O_SETBITVAR||i.handler_id==SCUMM_HANDLER_O_GETBITVAR);
 bool inventory_supported=version>0 && scumm_full_is_inventory_handler(i.handler_id);
 bool text_supported=scumm_full_is_text_handler(i.handler_id);
 AudioLogicOp audio_op;bool audio_supported=audio_handler(i.handler_id,&audio_op);
 bool resource_op=scumm_full_resource_handler(version,i.handler_id);
 bool object_preposition=i.handler_id==SCUMM_HANDLER_O2_SETOBJPREPOSITION || i.handler_id==SCUMM_HANDLER_O2_GETOBJPREPOSITION || i.handler_id==SCUMM_HANDLER_O2_IFCLASSOFIS;
 bool object_class=i.handler_id==SCUMM_HANDLER_O2_IFCLASSOFIS;
 bool object_preposition_get=i.handler_id==SCUMM_HANDLER_O2_GETOBJPREPOSITION;
 bool actor_op=full->actor_enabled && ((i.handler_id==SCUMM_HANDLER_O2_ACTOROPS && (i.subop==1 || i.subop==5)) ||
  i.handler_id==SCUMM_HANDLER_O2_WALKACTORTO || i.handler_id==SCUMM_HANDLER_O2_PUTACTOR ||
  i.handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR || i.handler_id==SCUMM_HANDLER_O_ANIMATEACTOR);
 if(i.op==S_DECODED_UNIMPLEMENTED&&!object_supported&&!owner_query&&!elevation_op&&!intrinsic_op&&!random_request&&!script_query&&!delay&&!actor_op&&!actor_query_supported&&!palette_op&&!name_op&&!costume_op&&!resource_op&&!object_preposition&&!audio_supported&&!camera_supported&&!room_ops&&!room_load&&!inventory_supported&&!text_supported&&!verb_op&&!v0_bits&&!box_flags)goto blocked;
 if(i.count>SCUMM_ARG_MAX){i.fault=S_OPCODE;goto fault;}
 if(cpu->retired==UINT64_MAX){i.fault=S_COUNTER_EXHAUSTED;goto fault;}
 for(unsigned n=0;n<i.count;n++){
  /* Bit-variable bases are unsigned fetchScriptWord values, not signed
   * getVarOrDirectWord operands. */
  if((i.op==S_SET_BIT_VAR&&n==0)||(i.op==S_GET_BIT_VAR&&n==1))values[n]=i.arg[n].value;
  else if(!scumm_full_resolve(version,full,&i.arg[n],&values[n]))goto badvar;
 }
 if(i.count && i.arg[0].kind==S_DEST)dest=i.arg[0].value;
 next=i.next;
 if(random_request){
  if(full->next_service_id==UINT64_MAX){i.fault=S_COUNTER_EXHAUSTED;goto fault;}
  ScummFullPending *pending=&full->pending;memset(pending,0,sizeof(*pending));
  pending->active=true;pending->id=++full->next_service_id;pending->epoch=full->service_epoch;
  pending->view_id=full->view_id;pending->slot=full->active_slot;pending->slot_generation=full->active_generation;pending->pc=i.pc;pending->next_pc=i.next;pending->destination=dest;
  pending->max_signed=values[1];pending->upper_bound=(uint32_t)values[1];pending->decoded=i;
  memcpy(pending->bytes,code+i.pc,i.size);
  if(capture){capture->insn=i;capture->resolved_count=i.count;memcpy(capture->resolved,values,sizeof(values));
   capture->service_phase=1;capture->service_id=pending->id;capture->service_epoch=pending->epoch;
   capture->service_max_signed=pending->max_signed;capture->service_upper=pending->upper_bound;}
  cpu->status=S_PENDING;return false;
 }
 if(text_supported){
  TextPrintContext *context=full->text_context;
  if(!context){full->text_blocked_reason=1;goto blocked;}
  bool ego=i.handler_id==SCUMM_HANDLER_O5_PRINTEGO||i.handler_id==SCUMM_HANDLER_O_PRINTEGO;
  int32_t actor=ego?full->vars[0]:values[0];unsigned actor_id=(uint8_t)(uint32_t)actor;
  if(actor_id==255){
   DialogContext *dialog=full->dialog_context;
   if(!dialog||!full->audio_talk_enabled||!full->audio_context||
      context->screen_width!=dialog->profile.screen_width){full->text_blocked_reason=4;goto blocked;}
   if(dialog->profile.screen_id==0){full->text_blocked_reason=8;goto blocked;}
   TextUIVirtualScreen screen=dialog_screen(dialog);
   NarratorCpuCallsite live={.text={.full=full,.code=code,.size=len,.pc=i.pc,.version=version,.dialect=dialect},.cpu=cpu,.screen=&screen};
   live.prepare=(TextPrepareRequest){.print={.version=version,.dialect=dialect,
     .enhancements_disabled=context->enhancements_disabled,.translation_disabled=context->translation_disabled,
     .plain_conversion_profile=context->plain_conversion_profile,.epoch=context->current.epoch,
     .slot_generation=full->active_generation,.slot=full->active_slot,.resolved_actor=actor,
     .screen_width=context->screen_width,.code=code,.code_size=len,.source=full->active_text_source,.insn=i},
    .variables=full->vars,.variable_count=full->variable_count,.variable_generation=cpu->retired,
    .slot_color_generation=dialog->message.generation,.platform_profile=dialog->profile.platform_profile,
    .game_known=1,.maniac=dialog->profile.maniac,.demo_known=1,.demo=dialog->profile.demo,
    .slot_color_before=dialog->message.string_slot_color};
   TextNameCpuContext name={.callsite=live.text,.cpu=cpu,.request=&live.prepare.print,
    .registry=full->live_view_registry,.digest=full->live_text_digest};
   live.prepare.print.variables=full->vars;live.prepare.print.variable_count=full->variable_count;
   live.prepare.print.expand_name=text_cpu_expand_name;live.prepare.print.expand_opaque=&name;
   TextPrepareStatus prepared=text_prepare_plan(&context->current,&live.prepare,narrator_cpu_prepare_verify,&live,&live.prepared);
   if(prepared!=PREP_READY){
    if(prepared==PREP_BAD_VARIABLE){i.fault=S_BAD_VAR;goto fault;}
    if(prepared==PREP_BAD_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
    if(prepared==PREP_CAPACITY){i.fault=S_CAPACITY;goto fault;}
    if(prepared==PREP_INVALID||prepared==PREP_STALE){i.fault=S_BAD_PC;goto fault;}
    full->text_blocked_reason=prepared==PREP_PROFILE?1:prepared==PREP_NAME?10:5;goto blocked;
   }
   ActorLogicSource source={.kind=3,.source_id=full->view_id,.pc=i.pc,
     .slot=full->active_slot,.slot_generation=full->active_generation};
   memcpy(source.code_sha256,full->active_text_source.code_sha256,65);
   memcpy(source.catalog_sha256,context->catalog_sha256,65);
   NarratorRequest request={.profile_version=1,.version=version,.dialect=dialect,
    .maniac=dialog->profile.maniac,.plain_ltr=dialog->profile.plain_ltr,.no_shadow=true,
    .features_known=true,.old256=dialog->profile.old256,.color16=dialog->profile.color16,
    .demo_known=true,.demo=dialog->profile.demo,.capture_history=capture&&full->capture_scene,
    .platform_profile=dialog->profile.platform_profile,.screen_width=dialog->profile.screen_width,
    .screen_top=dialog->profile.screen_top,.string_color=live.prepared.slot_color_after,
    .default_text_speed=dialog->message.default_text_speed,.text_live=&context->current,
    .converted=&live.prepared.after,.message=&dialog->message,.ui=&dialog->ui,.screen=&screen,
    .speech=&full->audio_talk,.audio=&full->audio_adapter,.audio_config=&full->audio_native,
    .audio_request={.source=source,.epoch=full->audio_talk.epoch,.speech_generation=full->audio_talk.generation,
     .audio_generation=full->audio_context->current.generation,.config_generation=full->audio_native.config_generation},
    .vars=full->vars,.variable_count=full->variable_count};
   NarratorPlan *plan=malloc(sizeof(*plan));if(!plan){i.fault=S_CAPACITY;goto fault;}
   NarratorStatus status=narrator_plan(&request,narrator_cpu_verify,narrator_cpu_audio_verify,&live,plan);
   if(status==NC_OK)status=narrator_commit(&request,narrator_cpu_verify,narrator_cpu_audio_verify,&live,plan,
    &context->current,&dialog->message,&dialog->ui,&screen,&full->audio_talk,full->vars);
   if(status!=NC_OK){free(plan);
    if(status==NC_CAPACITY){i.fault=S_CAPACITY;goto fault;}
    if(status==NC_INVALID||status==NC_STALE){i.fault=S_BAD_PC;goto fault;}
    full->text_blocked_reason=status==NC_SPEECH?6:status==NC_BACKGROUND?7:status==NC_LAYOUT?8:4;goto blocked;
   }
   if(capture&&full->capture_disasm){
    /* Direct source writes are DISASM evidence even when they do not change a
     * value. Reconstruct their bounded order from the staged transaction. */
    unsigned w=0;if(plan->var_count==3)capture->implicit_writes[w++]=(ScummTxnWrite){plan->var_index[2],plan->vars_before[2],255};
    capture->implicit_writes[w++]=(ScummTxnWrite){plan->var_index[0],plan->vars_before[0],255};
    capture->implicit_writes[w++]=(ScummTxnWrite){plan->var_index[1],plan->vars_before[1],0};
    size_t glyphs=strlen((const char *)plan->text_after.charset);
    for(size_t n=0;n<glyphs;n++)capture->implicit_writes[w++]=(ScummTxnWrite){plan->var_index[1],(int32_t)n,(int32_t)n+1};
    capture->implicit_write_count=w;
   }
   if(capture&&full->capture_scene)capture->narrator_change=plan;else free(plan);
  }else {
  if(!full->actor_enabled||!full->actor.state.actors||!full->actor.state.room_context_known){full->text_blocked_reason=2;goto blocked;}
  if(actor_id>=full->actor.state.actor_count){i.fault=S_BAD_ACTOR;goto fault;}
  uint8_t rooms[256];for(size_t n=0;n<full->actor.state.actor_count;n++)rooms[n]=full->actor.state.actors[n].room;
  TextPrintRequest request={.version=version,.dialect=dialect,.enhancements_disabled=context->enhancements_disabled,
   .translation_disabled=context->translation_disabled,.plain_conversion_profile=context->plain_conversion_profile,
   .room_known=full->actor.state.room_context_known,.current_room=full->actor.state.current_room,
   .actor_count=full->actor.state.actor_count,.actor_rooms=rooms,.epoch=context->current.epoch,
   .actor_generation=full->actor.state.actors[actor_id].generation,.slot_generation=full->active_generation,
   .slot=full->active_slot,.resolved_actor=actor,.screen_width=context->screen_width,
   .code=code,.code_size=len,.source=full->active_text_source,.insn=i,
   .variables=full->vars,.variable_count=full->variable_count};
  TextCpuCallsite live={.full=full,.code=code,.size=len,.pc=i.pc,.version=version,.dialect=dialect};
  TextNameCpuContext name={.callsite=live,.cpu=cpu,.request=&request,
   .registry=full->live_view_registry,.digest=full->live_text_digest};
  request.expand_name=text_cpu_expand_name;request.expand_opaque=&name;
  TextPrintPlan plan;TextPrintStatus status=text_print_plan(&context->current,&request,text_cpu_validate_callsite,&live,&plan);
  if(status==TP_READY)status=text_print_commit(&context->current,&request,text_cpu_validate_callsite,&live,&plan);
  if(status!=TP_READY){
   if(status==TP_BAD_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
   if(status==TP_CAPACITY){i.fault=S_CAPACITY;goto fault;}
   if(status==TP_BAD_VARIABLE){i.fault=S_BAD_VAR;goto fault;}
   if(status==TP_BAD_NAME_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
   if(status==TP_NAME_STALE){i.fault=S_BAD_PC;goto fault;}
   if(status==TP_INVALID||status==TP_STALE){i.fault=S_BAD_PC;goto fault;}
   full->text_blocked_reason=status==TP_NEEDS_IN_ROOM_TALK?3:status==TP_NEEDS_NARRATOR?4:status==TP_NEEDS_CONTROL?5:status==TP_NEEDS_ACTOR?2:status==TP_NEEDS_VARIABLE?9:status==TP_NEEDS_NAME?10:1;goto blocked;
  }
  if(capture && full->capture_scene){capture->has_text_change=true;capture->text_change=plan;}
  }
 }else if(box_flags){
  ActorGeometryContext *geometry=full->geometry_context;const FullResourceEntry *room=NULL;
  if(geometry && full->resource_context_enabled)for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++)if(full->resource_entries[n].kind==FULL_RESOURCE_ROOM&&full->resource_entries[n].id==geometry->resource_id){room=&full->resource_entries[n];break;}
  if(!geometry||!room||!full->actor_enabled||!full->geometry_verify){full->box_flags_blocked_reason=1;goto blocked;}
  BoxFlagsRequest request={.version=version,.dialect=dialect,.insn=i,.code=code,.code_size=len,.resolved_count=i.count,
   .view_id=full->view_id,.slot=full->active_slot,.slot_generation=full->active_generation,.actor_epoch=full->actor.state.reset_epoch};
  memcpy(request.resolved,values,i.count*sizeof values[0]);memcpy(request.catalog_sha256,full->actor.catalog_sha256,65);memcpy(request.code_sha256,full->active_code_sha256,65);
  BoxFlagsCpuCallsite live={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect,.retired=cpu->retired};BoxFlagsPlan plan;
  BoxFlagsStatus status=box_flags_plan(geometry,&full->actor.state,room,&request,box_flags_cpu_validate,&live,full->geometry_verify,NULL,&plan);
  if(status==BOX_FLAGS_CONTEXT_REQUIRED){full->box_flags_blocked_reason=1;goto blocked;}
  if(status==BOX_FLAGS_RANGE){full->box_flags_blocked_reason=2;goto blocked;}
  if(status!=BOX_FLAGS_OK){i.fault=S_BAD_PC;goto fault;}
  status=box_flags_ready(geometry,&full->actor.state,room,&plan,box_flags_cpu_validate,&live,full->geometry_verify,NULL);
  if(status!=BOX_FLAGS_OK){i.fault=S_BAD_PC;goto fault;}
  box_flags_apply(geometry,&plan);
  if(capture && full->capture_scene && plan.changed){capture->has_box_flags_change=true;capture->box_flags_before_retired=cpu->retired;capture->box_flags_change=plan;}
 }else if(v0_bits){
  V0BitsContext *context=full->v0_bits_context;if(!context){full->v0_bits_blocked_reason=1;goto blocked;}
  V0BitsRequest request={.insn=i,.code=code,.code_size=len,.resolved_count=i.count,.epoch=context->epoch,.generation=context->generation,
   .slot_generation=full->active_generation,.view_id=full->view_id,.slot=full->active_slot};
  memcpy(request.resolved,values,i.count*sizeof values[0]);memcpy(request.catalog_sha256,context->catalog_sha256,65);memcpy(request.code_sha256,full->active_code_sha256,65);
  V0BitsCpuCallsite live={.full=full,.cpu=cpu,.code=code,.size=len,.retired=cpu->retired};V0BitsPlan plan;
  V0BitsStatus status=v0_bits_plan(context,&request,v0_bits_cpu_validate,&live,&plan);
  if(status==V0_BITS_SHIFT_PROFILE){full->v0_bits_blocked_reason=2;goto blocked;}
  if(status!=V0_BITS_OK){i.fault=status==V0_BITS_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
  status=v0_bits_ready(context,&plan,v0_bits_cpu_validate,&live);
  if(status!=V0_BITS_OK){i.fault=status==V0_BITS_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
  v0_bits_apply(context,&plan);
  if(!plan.is_set){result=plan.result;write=true;through_write=true;}
  if(capture && full->capture_scene && plan.is_set && plan.old_byte!=plan.new_byte){capture->has_v0_bits_change=true;capture->v0_bits_before_retired=cpu->retired;capture->v0_bits_change=plan;}
 }else if(verb_op){
  if(i.subop!=0 && i.subop!=255){full->verb_blocked_reason=5;goto blocked;}
  if(i.subop==0 && (i.count<2 || values[1]<0 || values[1]>=(int32_t)(SCUMM_VERBS-1))){i.fault=S_BAD_VERB;goto fault;}
  VerbComplement *context=full->verb_complement;
  if(!context||!full->verb_authority||!full->verb_declaration||!full->verb_provenance||!full->live_runtime){full->verb_blocked_reason=1;goto blocked;}
  VerbComplementRequest request={.profile=full->verb_declaration->profile,.insn=i,.code=code,.code_size=len,.resolved_count=i.count,
   .epoch=context->epoch,.generation=context->generation,.slot_generation=full->active_generation,.view_id=full->view_id,.slot=full->active_slot};
  memcpy(request.resolved,values,i.count*sizeof values[0]);memcpy(request.catalog_sha256,context->catalog_sha256,65);memcpy(request.code_sha256,full->active_code_sha256,65);
  VerbComplementCpuCallsite live={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect};VerbComplementPlan plan;
  VerbComplementStatus status=verb_complement_plan(context,&request,verb_complement_cpu_validate,&live,&plan);
  if(status==VC_CAPACITY){i.fault=S_CAPACITY;goto fault;}
  if(status==VC_INVALID){i.fault=S_BAD_VERB;goto fault;}
  if(status==VC_STALE){i.fault=S_BAD_PC;goto fault;}
  if(status!=VC_READY){full->verb_blocked_reason=status==VC_NEEDS_DRAW?2:status==VC_NEEDS_HOVER?3:status==VC_NEEDS_NAME_SOURCE?4:5;goto blocked;}
  VerbEventsBefore *before=NULL;
  if(capture && full->capture_scene){
   before=malloc(sizeof *before);
   if(before){before->retired=cpu->retired;before->runtime=*full->live_runtime;before->provenance=*full->verb_provenance;before->complement=*context;
    before->complement.runtime=&before->runtime;before->complement.provenance=&before->provenance;}
   else capture->verb_observer_exhausted=true;
  }
  status=verb_complement_commit(context,&request,verb_complement_cpu_validate,&live,&plan);
  if(status!=VC_READY){free(before);i.fault=status==VC_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
  if(capture && full->capture_scene){capture->has_verb_change=true;capture->verb_change=plan;capture->verb_before=before;}
 }else if(room_load){
  full->room_load_target_known=true;full->room_load_target=values[0];
  if(!full->actor_enabled || !full->actor.state.room_context_known){full->room_load_blocked_reason=1;goto blocked;}
  if(values[0]!=(int32_t)full->actor.state.current_room){
   full->room_load_blocked_reason=3;
   DialogContext *dialog=full->dialog_context;RoomOwnedContext *owned=full->room_owned_context;
   if(dialog&&owned&&((owned->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&dialog->profile.platform_profile==1)||
      (owned->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&dialog->profile.platform_profile==2))&&full->text_context&&full->audio_context&&full->audio_talk_enabled){
    RoomStopTalkCpuCallsite live={.load={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect}};
    live.request=(RoomSameLoadRequest){.resolved_target=values[0],.version=version,.dialect=dialect,.profile=owned->profile};
    live.request.source=(RoomOwnedRequest){.epoch=owned->epoch,.generation=owned->generation,.actor_epoch=full->actor.state.reset_epoch,
     .room_generation=full->actor.state.room_generation,.slot_generation=full->active_generation,.source_view_id=full->view_id,
     .pc=i.pc,.slot=full->active_slot,.expected_room=full->actor.state.current_room};
    memcpy(live.request.source.code_sha256,full->active_code_sha256,65);memcpy(live.request.source.catalog_sha256,owned->catalog_sha256,65);
    ActorLogicSource source={.kind=3,.source_id=full->view_id,.pc=i.pc,.slot=full->active_slot,.slot_generation=full->active_generation};
    memcpy(source.code_sha256,full->active_code_sha256,65);memcpy(source.catalog_sha256,full->text_context->catalog_sha256,65);
    RoomStopTalkRequest request={.dialog=dialog,.text=&full->text_context->current,.speech=&full->audio_talk,
     .audio=&full->audio_adapter,.config=&full->audio_native,.vars=full->vars,.variable_count=full->variable_count,
     .version=version,.dialect=dialect,.maniac=dialog->profile.maniac,.screen_top=dialog->profile.screen_top,
     .audio_request={.source=source,.epoch=full->audio_talk.epoch,.speech_generation=full->audio_talk.generation,
      .audio_generation=full->audio_context->current.generation,.config_generation=full->audio_native.config_generation}};
    RoomStopTalkPlan plan;
    full->room_stop_preflight=(uint8_t)(1+room_stop_talk_plan(&request,room_stop_talk_cpu_verify,room_stop_talk_cpu_audio_verify,&live,&plan));
    if(owned->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&full->room_stop_preflight==1){
     RoomStartPlan start;RoomContinuationIdentity identity;RoomContinuation candidate=full->room_continuation;
     RoomContinuationCpu callsite={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect,.beginning=true};
     if(room_start_plan(&request,owned,&live.request.source,room_stop_talk_cpu_verify,room_stop_talk_cpu_audio_verify,room_start_cpu_fade_verify,&live,&start)==ROOM_START_READY&&
        room_continuation_capture(&callsite,&identity)&&room_start_ready(&request,owned,&live.request.source,room_stop_talk_cpu_verify,room_stop_talk_cpu_audio_verify,room_start_cpu_fade_verify,&live,&start)==ROOM_START_READY&&
        room_continuation_reserve(&candidate,&identity,room_continuation_cpu_verify,&callsite)){
      candidate.phase=ROOM_CONT_EXIT;
      if(capture&&full->capture_scene){capture->has_room_start_change=true;capture->room_start_change=start;capture->room_start_identity=candidate.parent;capture->insn=i;capture->resolved_count=i.count;memcpy(capture->resolved,values,sizeof(values));}
      room_start_apply(dialog,&full->audio_talk,owned,&start);full->room_continuation=candidate;
     }
    }
   }
   goto blocked;
  }
  RoomOwnedContext *room=full->room_owned_context;
  if(!room){full->room_load_blocked_reason=2;goto blocked;}
  if(room->profile!=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK){full->room_load_blocked_reason=4;goto blocked;}
  RoomSameLoadRequest request={.resolved_target=values[0],.version=version,.dialect=dialect,.profile=room->profile};
  request.source=(RoomOwnedRequest){.epoch=room->epoch,.generation=room->generation,.actor_epoch=full->actor.state.reset_epoch,
   .room_generation=full->actor.state.room_generation,.slot_generation=full->active_generation,.source_view_id=full->view_id,
   .pc=i.pc,.slot=full->active_slot,.expected_room=full->actor.state.current_room};
  memcpy(request.source.code_sha256,full->active_code_sha256,65);memcpy(request.source.catalog_sha256,room->catalog_sha256,65);
  RoomSameLoadCpuCallsite live={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect};
  RoomSameLoadPlan plan;RoomSameLoadStatus status=room_same_load_stage(&request,&full->actor.state,room,room_same_load_cpu_validate,&live,&plan);
  if(status==ROOM_SAME_LOAD_CAPACITY){i.fault=S_CAPACITY;goto fault;}
  if(status!=ROOM_SAME_LOAD_READY){i.fault=S_BAD_PC;goto fault;}
  status=room_same_load_commit(&plan,&request,&full->actor.state,room,room_same_load_cpu_validate,&live,NULL);
  if(status!=ROOM_SAME_LOAD_READY){i.fault=status==ROOM_SAME_LOAD_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
  if(capture && full->capture_scene){capture->has_room_same_load_change=true;capture->room_same_load_change=plan;}
 }else if(room_ops && i.subop!=1){
  if(i.subop==2){
   RoomOwnedContext *context=full->room_owned_context;
   if(!context){full->room_color_blocked_reason=1;goto blocked;}
   if(context->profile!=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK){full->room_color_blocked_reason=3;goto blocked;}
   if(!full->actor_enabled || !full->actor.state.room_context_known || full->actor.state.current_room>UINT8_MAX){full->room_color_blocked_reason=1;goto blocked;}
   RoomColorRequest request={.a=values[0],.b=values[1],.selector=(uint8_t)i.arg[2].value};
   request.source=(RoomOwnedRequest){.epoch=context->epoch,.generation=context->generation,.actor_epoch=full->actor.state.reset_epoch,
    .room_generation=full->actor.state.room_generation,.slot_generation=full->active_generation,.source_view_id=full->view_id,
    .pc=i.pc,.slot=full->active_slot,.expected_room=full->actor.state.current_room};
   memcpy(request.source.code_sha256,full->active_code_sha256,65);memcpy(request.source.catalog_sha256,context->catalog_sha256,65);
   RoomColorCpuCallsite live={.full=full,.cpu=cpu,.room=context,.code=code,.size=len,.version=version,.dialect=dialect};
   RoomColorPlan plan;RoomColorStatus status=room_color_plan(context,&request,room_color_cpu_validate,&live,&plan);
   if(status==ROOM_COLOR_INDEX_REQUIRED){full->room_color_blocked_reason=2;goto blocked;}
   if(status==ROOM_COLOR_CAPACITY){i.fault=S_CAPACITY;goto fault;}
   if(status!=ROOM_COLOR_OK){i.fault=S_BAD_PC;goto fault;}
   status=room_color_commit(context,&request,&live,&plan);
   if(status!=ROOM_COLOR_OK){i.fault=status==ROOM_COLOR_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
   if(capture && full->capture_scene){capture->has_room_color_change=true;capture->room_color_change=plan;}
  }
 }else if(camera_supported && i.handler_id==SCUMM_HANDLER_O5_ACTORFOLLOWCAMERA){
  ScummCameraContext *context=full->camera_context;ScummUIContext *ui=full->ui_context;
  if(!context){full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_PROFILE;goto blocked;}
  ScummCameraActor actors[256];ScummCameraEnvironment env;
  if(!scumm_full_camera_environment(full,version,dialect,false,&env,actors)){
   full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_ACTOR;goto blocked;
  }
  ScummCameraResult plan;
  ScummCameraStatus status=scumm_camera_plan_capture(&context->current,&env,SCUMM_CAMERA_FOLLOW_ACTOR,values[0],capture && full->capture_scene,&plan);
  if(status!=SCUMM_CAMERA_PLAN_READY){
   if(status==SCUMM_CAMERA_INVALID){i.fault=S_BAD_ACTOR;goto fault;}
   full->camera_blocked_reason=status==SCUMM_CAMERA_NEEDS_ROOM_TRANSITION?2:1;full->camera_pending_needs=plan.needs;
   if(status==SCUMM_CAMERA_NEEDS_ROOM_TRANSITION)full->camera_target_room=plan.target_room;
   goto blocked;
  }
  if(!scumm_full_camera_environment(full,version,dialect,true,&env,actors) || plan.effects.scroll_script_calls){
   full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_ROOM;goto blocked;
  }
  if(!ui||!full->live_runtime||!scumm_ui_viewport_matches(ui,context)){
   full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_PROFILE;goto blocked;
  }
  ObjectInventoryHeadlessUI staged=ui->ui;ScummInventoryUiPlan ui_plan;
  for(unsigned n=0;n<plan.effects.inventory_script_ex_calls;n++){
   ScummInventoryUiStatus u=scumm_inventory_ui_plan(full->live_runtime,full->vars,full->variable_count,version,dialect,SCUMM_INVENTORY_UI_SCRIPT_EX,&staged,&ui_plan);
   if(u!=SCUMM_INVENTORY_UI_READY || scumm_inventory_ui_apply(full->live_runtime,full->vars,full->variable_count,version,dialect,SCUMM_INVENTORY_UI_SCRIPT_EX,&staged,&ui_plan)!=SCUMM_INVENTORY_UI_READY){
    full->camera_blocked_reason=3;full->camera_pending_needs=ui_plan.needs;goto blocked;
   }
  }
  if(capture && full->capture_scene){
   capture->has_camera_change=true;capture->camera_follow=true;capture->camera_change=plan;
   capture->follow_mouse_before=ui->ui.mouse_over_box;capture->follow_mouse_after=staged.mouse_over_box;
   capture->follow_ui_generation_before=ui->ui.generation;capture->follow_ui_generation_after=staged.generation;
  }
  for(size_t n=1;n<full->actor.state.actor_count;n++){
   ActorLogicActor *a=&full->actor.state.actors[n];
   if(a->room==env.current_room && !a->need_redraw){
    if(capture && full->capture_scene)capture->follow_redraw_changed[n]=1;
    a->need_redraw=true;
   }
  }
  ui->ui.mouse_over_box=staged.mouse_over_box;ui->ui.generation=staged.generation;
  context->current=plan.after;
 }else if(camera_supported){
  ScummCameraContext *context=full->camera_context;if(!context){full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_PROFILE;goto blocked;}
  const ScummCameraProfile *profile=&context->profile;const ScummCameraBindings *bindings=&context->bindings;
  ScummCameraEnvironment env={.version=version,.dialect=dialect,.state_context_known=true,.screen_width=profile->screen_width,.room_width=profile->room_width,
   .strip_count=profile->strip_count,.strip_count_known=profile->strip_count_known,.trigger_context_known=profile->trigger_known,
   .screen_start_strip_known=profile->strip_known,.snap_scroll=profile->snap_scroll,.variable_count_known=true,.variable_count=full->variable_count};
  if(bindings->minimum>=0){env.min_x_binding=env.min_x_known=true;env.min_x=full->vars[bindings->minimum];env.camera_min_var_binding=true;env.camera_min_variable=bindings->minimum;}
  if(bindings->maximum>=0){env.max_x_binding=env.max_x_known=true;env.max_x=full->vars[bindings->maximum];env.camera_max_var_binding=true;env.camera_max_variable=bindings->maximum;}
  if(bindings->position>=0){env.camera_pos_binding=true;env.camera_pos_variable=bindings->position;}
  if(bindings->fast>=0){env.fast_x_binding=env.fast_x_known=true;env.fast_x_value=full->vars[bindings->fast];}
  if(bindings->scroll_script>=0){env.scroll_script_binding=env.scroll_script_value_known=true;env.scroll_script_id=full->vars[bindings->scroll_script];}
  bool scroll=i.handler_id==SCUMM_HANDLER_O2_ROOMOPS;
  if(scroll){
   const ActorGeometryContext *g=full->geometry_context;const FullResourceEntry *room=NULL;
   if(g)for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++)if(full->resource_entries[n].kind==FULL_RESOURCE_ROOM && full->resource_entries[n].id==g->resource_id){room=&full->resource_entries[n];break;}
   bool bound=profile->room_known && g && room && room->bytes && room->size>=6 && room->resident && full->geometry_verify &&
    room->identity.view_id==g->resource_view_id && room->identity.generation==g->resource_generation &&
    full->actor_enabled && full->actor.state.room_context_known && full->actor.state.current_room==profile->room_id &&
    g->room==profile->room_id && g->room_generation==profile->room_generation && full->actor.state.room_generation==g->room_generation &&
    profile->room_width==(int32_t)(room->bytes[4]|((uint16_t)room->bytes[5]<<8)) && full->geometry_verify(room->bytes,room->size,g->resource_sha256,NULL);
   if(!bound){full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_ROOM;goto blocked;}
   env.current_room_known=true;env.current_room=profile->room_id;
  }
  ScummCameraResult plan;ScummCameraStatus status=scroll?scumm_camera_plan_scroll_limits(&context->current,&env,values[0],values[1],&plan):
   scumm_camera_plan_capture(&context->current,&env,i.handler_id==SCUMM_HANDLER_O2_PANCAMERATO?SCUMM_CAMERA_PAN_TO:SCUMM_CAMERA_SET_AT,values[0],capture && full->capture_scene,&plan);
  if(status!=SCUMM_CAMERA_PLAN_READY){if(status==SCUMM_CAMERA_INVALID){i.fault=S_BAD_PC;goto fault;}full->camera_blocked_reason=1;full->camera_pending_needs=plan.needs;goto blocked;}
  if(plan.effects.scroll_script_calls || plan.effects.inventory_script_ex_calls || plan.effects.viewport_refresh_calls){full->camera_blocked_reason=1;full->camera_pending_needs=SCUMM_CAMERA_NEED_SCROLL_SCRIPT;goto blocked;}
  if(plan.effects.write_camera_min_x){unsigned n=plan.effects.camera_min_variable;if(capture)capture->implicit_writes[capture->implicit_write_count++]=(ScummTxnWrite){n,full->vars[n],plan.effects.camera_min_value};full->vars[n]=plan.effects.camera_min_value;}
  if(plan.effects.write_camera_max_x){unsigned n=plan.effects.camera_max_variable;if(capture)capture->implicit_writes[capture->implicit_write_count++]=(ScummTxnWrite){n,full->vars[n],plan.effects.camera_max_value};full->vars[n]=plan.effects.camera_max_value;}
  if(capture && full->capture_scene){capture->has_camera_change=true;capture->camera_change=plan;}
  context->current=plan.after;
 }else if(audio_supported){
  int32_t sound=audio_op==AUDIO_STOP_ALL?0:audio_op==AUDIO_IS_RUNNING?values[1]:values[0];
  if(audio_op==AUDIO_IS_RUNNING && sound==0){result=0;write=true;through_write=true;}
  else{
   if(!full->audio_context || !full->audio_adapter.initialized){full->audio_blocked_reason=1;full->audio_gate=AUDIO_HEADLESS_BAD_PROFILE;full->audio_status=AUDIO_INVALID;goto blocked;}
   if(full->next_audio_operation==UINT64_MAX){i.fault=S_COUNTER_EXHAUSTED;goto fault;}
   AudioLogicState before;if(capture && full->capture_scene)before=full->audio_context->current;
   AudioLogicRequest request={.reset_epoch=full->audio_context->current.reset_epoch,.state_generation=full->audio_context->current.generation,
    .operation_id=full->next_audio_operation+1,.version=version,.dialect=dialect,.op=audio_op,.sound=sound,.game_hooks_disabled=true};
   request.source.kind=3;request.source.source_id=full->view_id;request.source.pc=i.pc;request.source.slot=full->active_slot;request.source.slot_generation=full->active_generation;
   memcpy(request.source.code_sha256,full->active_code_sha256,65);memcpy(request.source.catalog_sha256,full->audio_context->catalog_sha256,65);
   if(audio_op==AUDIO_IS_RUNNING && sound>=0)for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++){
    const FullResourceEntry *entry=&full->resource_entries[n];if(entry->kind==FULL_RESOURCE_SOUND && entry->id==sound){request.resource_generation=entry->identity.generation;break;}}
   AudioLogicResult audio={.status=AUDIO_INVALID};AudioHeadlessGate gate=audio_op==AUDIO_IS_RUNNING?audio_headless_query(&full->audio_adapter,&full->audio_native,&request,&audio):audio_headless_apply(&full->audio_adapter,&full->audio_native,&request,&audio);
   full->audio_status=audio.status;full->audio_gate=gate;
   if(gate!=AUDIO_HEADLESS_READY || (audio.status!=AUDIO_APPLIED && audio.status!=AUDIO_VALUE)){
    if(audio.status==AUDIO_QUEUE_FULL){i.fault=S_CAPACITY;goto fault;}
    full->audio_blocked_reason=1;goto blocked;
   }
   full->next_audio_operation=request.operation_id;
   if(audio_op==AUDIO_IS_RUNNING){result=audio.value;write=true;through_write=true;}
   if(capture && audio.timer_written)capture->implicit_writes[capture->implicit_write_count++]=(ScummTxnWrite){17,audio.timer_before,0};
   if(capture && audio.last_sound_var_written)capture->implicit_writes[capture->implicit_write_count++]=(ScummTxnWrite){37,audio.last_sound_var_before,sound};
   if(capture && full->capture_scene && audio.status==AUDIO_APPLIED){capture->has_audio_change=true;capture->audio_before=before;capture->audio_after=full->audio_context->current;capture->audio_change=audio;}
  }
 }else if(inventory_supported){
  bool pickup=i.handler_id==SCUMM_HANDLER_O2_PICKUPOBJECT;
  if(values[0]<1){i.fault=S_BAD_OBJECT;goto fault;}
  /* getObjectIndex compares the full int against uint16 ObjectData.obj_nr;
   * a value above 65535 cannot match any local row. */
  if(pickup && values[0]>65535){
   /* Source-proven no-op after canonical operand resolution. */
  }else{
  ObjectContextRuntime *context=full->object_context;
  if(!context || !full->live_runtime){full->object_blocked_reason=1;goto blocked;}
  ObjectContextBindings bindings={.owner=full->object_tables.owner,.state=full->object_tables.state,
   .table_count=full->object_tables.count,.owner_known=1,.state_known=1,
   .object_table_known=full->object_tables.count>0,.local_table_known=1};
  ObjectContextCallsite call={.version=version,.dialect=dialect,.old_bundle=context->old_bundle,
   .operation=pickup?OI_PICKUP:OI_SET_OWNER,.resolved_id=values[0],.resolved_secondary=pickup?0:values[1],
   .view_id=full->view_id,.pc=i.pc,.next_pc=i.next,.slot=full->active_slot,
   .slot_generation=full->active_generation,.object_epoch=context->epoch};
  memcpy(call.code_sha256,full->active_code_sha256,65);memcpy(call.catalog_sha256,context->catalog_sha256,65);
  ObjectCpuCallsite live={.version=version,.dialect=dialect,.code=code,.size=len,.full=full,.pc=i.pc};
  memcpy(live.catalog_sha256,context->catalog_sha256,65);
  ObjectInventoryGameProfile game={.game_identity_known=full->resource_context_enabled,.maniac_game=full->resource_game_maniac,
   .copy_protection_known=full->object_tables.count>0,.copy_protection_disabled=0};
  ObjectInventoryHeadlessInputs inputs={.room_known=full->actor_enabled&&full->actor.state.room_context_known,
   .current_room=full->actor.state.current_room,.ego_owner_known=full->variable_count>0,.ego_owner=full->vars[0],
   .root_scope=full->live_root_scope};
  ObjectInventoryHeadlessUI *ui=full->ui_context?&full->ui_context->ui:NULL;
  ObjectInventoryHeadlessStage staged={0};
  ObjectInventoryHeadlessStatus status=object_inventory_headless_stage(context,&call,&bindings,full->live_runtime,
   full->live_scheduler,&game,&inputs,ui,object_cpu_validate_callsite,&live,&staged);
  if(status==OIHH_READY && (!full->ui_context||!scumm_ui_viewport_matches(full->ui_context,full->camera_context)))status=OIHH_PENDING_CONTEXT;
  if(status==OIHH_READY||status==OIHH_NOOP)status=object_inventory_headless_apply(context,&call,&bindings,
   full->object_tables.owner,full->object_tables.state,full->live_runtime,full->live_scheduler,&game,&inputs,ui,
   object_cpu_validate_callsite,&live,&staged);
  if(status!=OIHH_READY && status!=OIHH_NOOP){
   uint32_t needs=staged.object_stage.result.needs,hooks=staged.object_stage.required_hooks;object_inventory_headless_stage_clear(&staged);
   if(status==OIHH_CAPACITY){i.fault=S_CAPACITY;goto fault;}
   if(status==OIHH_INVALID||status==OIHH_STALE){i.fault=S_BAD_OBJECT;goto fault;}
   full->object_blocked_reason=status==OIHH_PENDING_SOURCE_HOOK?2:1;full->object_pending_needs=needs;full->object_required_hooks=hooks;goto blocked;
  }
  if(status==OIHH_READY && capture && full->capture_scene){capture->has_inventory_change=true;capture->inventory_change=staged;memset(&staged,0,sizeof staged);}
  object_inventory_headless_stage_clear(&staged);
  }
 }else if(object_preposition && !object_preposition_get && !object_class && dialect==FULL_RESOURCE_NES){
  /* Source consumes both operands before this platform-specific no-op. */
 }else if(object_preposition){
  ObjectContextRuntime *context=full->object_context;
  if(!context){full->object_blocked_reason=1;goto blocked;}
  ObjectContextBindings bindings={.owner=full->object_tables.owner,.state=full->object_tables.state,.table_count=full->object_tables.count,
   .owner_known=1,.state_known=1,.object_table_known=full->object_tables.count>0,.local_table_known=1};
  ObjectContextCallsite call={.version=version,.dialect=dialect,.old_bundle=context->old_bundle,.operation=object_class?OI_CLASS_TEST:object_preposition_get?OI_GET_PREPOSITION:OI_SET_PREPOSITION,.resolved_id=object_preposition_get?values[1]:values[0],.resolved_secondary=object_preposition_get?0:values[1],
   .view_id=full->view_id,.pc=i.pc,.next_pc=i.next,.slot=full->active_slot,.slot_generation=full->active_generation,.object_epoch=context->epoch};
  memcpy(call.code_sha256,full->active_code_sha256,65);memcpy(call.catalog_sha256,context->catalog_sha256,65);
  ObjectCpuCallsite live={.version=version,.dialect=dialect,.code=code,.size=len,.full=full,.pc=i.pc,.destination=dest};memcpy(live.catalog_sha256,context->catalog_sha256,65);
  ObjectContextStage staged={0};ObjectContextStatus status=object_context_stage(context,&call,&bindings,object_cpu_validate_callsite,&live,&staged);
  if(status!=OBJECT_CONTEXT_OK){uint32_t needs=staged.result.needs;object_context_stage_clear(&staged);if(status==OBJECT_CONTEXT_CAPACITY){i.fault=S_CAPACITY;goto fault;}if(status==OBJECT_CONTEXT_INVALID || status==OBJECT_CONTEXT_STALE || status==OBJECT_CONTEXT_PROVENANCE){i.fault=S_BAD_OBJECT;goto fault;}full->object_blocked_reason=1;full->object_pending_needs=needs;goto blocked;}
  if(object_preposition_get){result=staged.result.result_value;write=true;through_write=true;}
  if(object_class)cond=!staged.result.branch_taken;
  if(staged.change_count){status=object_context_apply_preposition(context,&staged,object_cpu_validate_callsite,&live);
   if(status!=OBJECT_CONTEXT_OK){object_context_stage_clear(&staged);i.fault=status==OBJECT_CONTEXT_CAPACITY?S_CAPACITY:S_BAD_OBJECT;goto fault;}
   if(capture && full->capture_scene){capture->has_object_context_change=true;capture->object_context_change=staged.changes[0];}}
  object_context_stage_clear(&staged);
 }else if(costume_op){
  if(values[0]<0 || (uint32_t)values[0]>=full->actor.state.actor_count){i.fault=S_BAD_ACTOR;goto fault;}
  if(!full->costume_context || dialect!=ACTOR_LOGIC_CLASSIC || full->actor.state.geometry_pending){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
  unsigned actor_id=values[0];uint16_t palette_before[16];
  if(full->actor.state.actors[actor_id].visible){
   if(!full->presentation_context){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_VISIBILITY;goto blocked;}
   if(full->actor.state.actors[actor_id].moving){
    if(!full->actor_redirect_frames || !full->actor_walk_scripts || full->actor_walk_scripts[actor_id] ||
       (full->actor.state.current_room && (!full->geometry_context || !full->show_scale_context))){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_WALK_SCRIPT;goto blocked;}
    uint8_t *f=full->actor_redirect_frames+(size_t)actor_id*5;ActorShowFrames frames={f[0],f[1],f[2],f[3],f[4]};
    unsigned frame=frames.stand;if(frame>=56 && frame<=60)frame=f[frame-56];if(frame==62){i.fault=S_OPCODE;goto fault;}
    size_t count=full->resource_runtime.catalog.entry_count;memcpy(full->resource_shadow,full->resource_entries,count*sizeof(*full->resource_shadow));
    FullResourceCatalog catalog=full->resource_runtime.catalog;catalog.entries=full->resource_shadow;
    FullResourceEntry *old_input=NULL,*new_input=NULL;enum FullResourceStatus old_status=FULL_RESOURCE_ALREADY_RESIDENT,new_status=FULL_RESOURCE_ALREADY_RESIDENT;
    uint16_t old_id=full->actor.state.actors[actor_id].costume,new_id=(uint16_t)values[1];
    bool old_needed=old_id && full->actor.state.room_context_known && full->actor.state.actors[actor_id].room==full->actor.state.current_room;
    if(old_needed){old_status=stage_costume_load(full,&catalog,version,old_id,&old_input);
     if(old_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
     if(old_status!=FULL_RESOURCE_OK && old_status!=FULL_RESOURCE_ALREADY_RESIDENT){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}}
    ActorLogicSource source={.kind=3,.source_id=full->view_id,.pc=i.pc,.slot=full->active_slot,.slot_generation=full->active_generation};
    memcpy(source.code_sha256,full->active_code_sha256,65);memcpy(source.catalog_sha256,full->actor.catalog_sha256,65);
    ActorLogicActor actors[256];ActorCostumeLive live[256];size_t actor_count=full->actor.state.actor_count;
    memcpy(actors,full->actor.state.actors,actor_count*sizeof(*actors));memcpy(live,full->costume_context->current,actor_count*sizeof(*live));live[actor_id].data.needs_init=true;actors[actor_id].moving=0;
    ActorLogicState tmp_state=full->actor.state;tmp_state.actors=actors;ActorCostumeContext tmp_costume=*full->costume_context;tmp_costume.current=live;
    ActorCostumeDecodeRequest old_request;costume_request(&old_request,full,version,actor_id,frame,actors[actor_id].facing,old_input,i.pc);
    ActorCostumeBridgeResult old_check=actor_costume_start(&tmp_state,&tmp_costume,&old_request,old_input,full->costume_verify,false,true);
    if(old_check.status!=ACB_CHANGED && old_check.status!=ACB_UNCHANGED){if(old_check.status==ACB_INVALID || old_check.status==ACB_BAD_RESOURCE){i.fault=S_BAD_RESOURCE;goto fault;}full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
    if(full->actor.state.current_room && new_id){new_status=stage_costume_load(full,&catalog,version,new_id,&new_input);
     if(new_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
     if(new_status!=FULL_RESOURCE_OK && new_status!=FULL_RESOURCE_ALREADY_RESIDENT){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}}
    const ActorGeometryContext *geometry=full->geometry_context;const FullResourceEntry *room=NULL;
    if(geometry)for(size_t n=0;n<count;n++)if(full->resource_entries[n].kind==FULL_RESOURCE_ROOM && full->resource_entries[n].id==geometry->resource_id){room=&full->resource_entries[n];break;}
    ActorGeometryGame game=full->actor.game==FULL_ACTOR_MANIAC?ACTOR_GAME_MANIAC:ACTOR_GAME_OTHER;
    ActorShowScale scale=full->show_scale_context?full->show_scale_context->current[actor_id]:(ActorShowScale){0};
    ActorVisibleMovingResult *moving=malloc(sizeof(*moving));if(!moving){i.fault=S_CAPACITY;goto fault;}
    *moving=actor_visible_moving(&full->actor.state,full->costume_context,full->presentation_context->current,full->presentation_context->count,geometry,&source,version,actor_id,values[1],full->actor.state.reset_epoch,full->actor.state.actors[actor_id].generation,0,true,capture && full->capture_scene,scale,full->actor_palette,full->actor_palette_count,room,full->geometry_verify,NULL,full->vars,full->variable_count,game,old_input,full->costume_verify,new_input,full->costume_verify,&frames);
    if(moving->status!=AVM_OK){ActorVisibleMovingStatus failed=moving->status;ActorShowStatus show_failed=moving->rest.show.status;ActorVisiblePipelineStatus rest_failed=moving->rest.status;free(moving);if(failed==AVM_CAPACITY || rest_failed==AVP_CAPACITY || show_failed==SHOW_CAPACITY){i.fault=S_CAPACITY;goto fault;}if(failed==AVM_BAD_FRAME || show_failed==SHOW_BAD_FRAME){i.fault=S_OPCODE;goto fault;}if(show_failed==SHOW_BAD_RESOURCE){i.fault=S_BAD_RESOURCE;goto fault;}full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_VISIBILITY;goto blocked;}
    if(capture && full->capture_scene){capture->has_moving_change=true;capture->costume_actor=actor_id;capture->moving_change=*moving;capture->moving_old_loaded=old_needed && old_status==FULL_RESOURCE_OK;capture->moving_new_loaded=new_id && full->actor.state.current_room && new_status==FULL_RESOURCE_OK;
     if(old_input){ActorCostumeDecodeRequest req;costume_request(&req,full,version,actor_id,0,0,old_input,i.pc);capture->moving_old_view=old_input->identity.view_id;capture->moving_old_id=old_id;memcpy(capture->moving_old_sha256,req.resource_sha256,65);}
     if(new_input){ActorCostumeDecodeRequest req;costume_request(&req,full,version,actor_id,0,0,new_input,i.pc);capture->moving_new_view=new_input->identity.view_id;capture->moving_new_id=new_id;memcpy(capture->moving_new_sha256,req.resource_sha256,65);}}
    for(size_t n=0;n<count;n++)full->resource_entries[n].resident=full->resource_shadow[n].resident;
    if(moving->room_zero){full->actor.state.actors[actor_id]=moving->zero_actor;full->costume_context->current[actor_id]=moving->zero_costume;full->presentation_context->current[actor_id]=moving->zero_presentation;memcpy(full->actor_palette+(size_t)actor_id*256,moving->zero_palette,sizeof(moving->zero_palette));}
    else{full->actor.state.actors[actor_id]=moving->rest.show.actor;full->costume_context->current[actor_id]=moving->rest.show.after;full->show_scale_context->current[actor_id]=moving->rest.show.scale;full->presentation_context->current[actor_id]=moving->rest.presentation;memcpy(full->actor_palette+(size_t)actor_id*256,moving->rest.palette,sizeof(moving->rest.palette));}
    free(moving);
    full->costume_status=ACB_CHANGED;
   }else    if(full->actor.state.current_room!=0){
    if(!full->geometry_context || !full->show_scale_context || !full->actor_redirect_frames || !full->actor_walk_scripts){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_VISIBILITY;goto blocked;}
    if(full->actor.state.actors[actor_id].moving || full->actor_walk_scripts[actor_id]){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_WALK_SCRIPT;goto blocked;}
    const ActorGeometryContext *geometry=full->geometry_context;const FullResourceEntry *room=NULL,*input=NULL;
    FullResourceEntry *resource=costume_resource(full,(uint16_t)values[1]);enum FullResourceStatus resource_status=FULL_RESOURCE_ALREADY_RESIDENT;
    size_t count=full->resource_runtime.catalog.entry_count;FullResourceCatalog catalog=full->resource_runtime.catalog;FullResourceResult effect;
    for(size_t n=0;n<count;n++)if(full->resource_entries[n].kind==FULL_RESOURCE_ROOM && full->resource_entries[n].id==geometry->resource_id){room=&full->resource_entries[n];break;}
    if((uint16_t)values[1]){
     memcpy(full->resource_shadow,full->resource_entries,count*sizeof(*full->resource_shadow));catalog.entries=full->resource_shadow;
     FullResourceRequest load={.version=version,.dialect=FULL_RESOURCE_CLASSIC,.op=FULL_RESOURCE_OP_ROUTINE,.subcommand=0x21,.resolved_id=(uint16_t)values[1]};
     if(resource){load.identity_is_bound=1;load.expected_identity=resource->identity;}
     resource_status=full_resource_apply(&catalog,&load,&effect);full->resource_status=resource_status;
     if(resource_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
     if(resource_status!=FULL_RESOURCE_OK && resource_status!=FULL_RESOURCE_ALREADY_RESIDENT){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
     for(size_t n=0;n<count;n++)if(full->resource_shadow[n].kind==FULL_RESOURCE_COSTUME && full->resource_shadow[n].id==(uint16_t)values[1]){input=&full->resource_shadow[n];break;}
    }
    ActorLogicSource source={.kind=3,.source_id=full->view_id,.pc=i.pc,.slot=full->active_slot,.slot_generation=full->active_generation};
    memcpy(source.code_sha256,full->active_code_sha256,65);memcpy(source.catalog_sha256,full->actor.catalog_sha256,65);
    uint8_t *f=full->actor_redirect_frames+(size_t)actor_id*5;ActorShowFrames frames={f[0],f[1],f[2],f[3],f[4]};
    ActorGeometryGame game=full->actor.game==FULL_ACTOR_MANIAC?ACTOR_GAME_MANIAC:ACTOR_GAME_OTHER;
    ActorVisiblePipelineResult staged=actor_visible_pipeline(&full->actor.state,full->costume_context,full->presentation_context->current,full->presentation_context->count,geometry,&source,version,actor_id,values[1],full->actor.state.reset_epoch,full->actor.state.actors[actor_id].generation,full->actor_walk_scripts[actor_id],true,capture && full->capture_scene,full->show_scale_context->current[actor_id],full->actor_palette,full->actor_palette_count,room,full->geometry_verify,NULL,full->vars,full->variable_count,game,input,full->costume_verify,&frames);
    if(staged.status!=AVP_OK){if(staged.status==AVP_CAPACITY || staged.show.status==SHOW_CAPACITY){i.fault=S_CAPACITY;goto fault;}if(staged.show.status==SHOW_BAD_FRAME){i.fault=S_OPCODE;goto fault;}if(staged.show.status==SHOW_BAD_RESOURCE){i.fault=S_BAD_RESOURCE;goto fault;}full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_VISIBILITY;goto blocked;}
    if(capture && full->capture_scene){capture->has_show_change=true;capture->costume_actor=actor_id;capture->show_change=staged;capture->show_resource_loaded=resource && resource_status==FULL_RESOURCE_OK; if(resource){ActorCostumeDecodeRequest req;costume_request(&req,full,version,actor_id,0,0,resource,i.pc);capture->show_resource_id=resource->identity.view_id;capture->show_resource_logical_id=resource->id;memcpy(capture->show_resource_sha256,req.resource_sha256,65);}}
    if(resource && resource_status==FULL_RESOURCE_OK)resource->resident=1;
    full->actor.state.actors[actor_id]=staged.show.actor;full->costume_context->current[actor_id]=staged.show.after;full->show_scale_context->current[actor_id]=staged.show.scale;
    full->presentation_context->current[actor_id]=staged.presentation;memcpy(full->actor_palette+(size_t)actor_id*256,staged.palette,sizeof(staged.palette));full->costume_status=ACB_CHANGED;
   }else{
   ActorCostumeVisibleResult visible=actor_costume_visible_zero(&full->actor.state,full->costume_context,
       full->presentation_context->current,full->presentation_context->count,version,values[0],values[1],
       full->actor.state.reset_epoch,full->actor.state.actors[actor_id].generation,full->actor_palette,
       full->actor_palette_count,capture && full->capture_scene);
   if(visible.status==ACV_NEED_ROOM || visible.status==ACV_NEED_MOVEMENT){
    full->costume_status=ACB_NEED_VISIBLE;full->actor_blocked_reason=4;
    full->actor_pending_needs=visible.status==ACV_NEED_ROOM?ACTOR_NEEDS_VISIBILITY:ACTOR_NEEDS_WALK_SCRIPT;goto blocked;
   }
   if(visible.status!=ACV_CHANGED){i.fault=S_BAD_ACTOR;goto fault;}
   full->costume_status=ACB_CHANGED;
   if(capture && full->capture_scene){capture->has_visible_change=true;capture->visible_change=visible;}
   }
  }else{
  if(capture && full->capture_scene)memcpy(palette_before,full->actor_palette+(size_t)actor_id*256,sizeof(palette_before));
  ActorCostumeBridgeResult change=actor_costume_assign(&full->actor.state,full->costume_context,version,values[0],values[1],
      full->actor.state.reset_epoch,full->actor.state.actors[actor_id].generation,full->actor_palette,full->actor_palette_count);
  full->costume_status=change.status;
  if(change.status==ACB_NEED_VISIBLE){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
  if(change.status!=ACB_CHANGED){i.fault=S_BAD_ACTOR;goto fault;}
  if(capture && full->capture_scene){capture->has_costume_change=true;capture->costume_actor=actor_id;
   capture->costume_before=change.costume_before;capture->costume_after=change.costume_after;
   capture->costume_redraw_before=change.redraw_before;capture->costume_redraw_after=change.redraw_after;
   capture->costume_state_before=change.before;capture->costume_state_after=change.after;
   memcpy(capture->costume_palette_before,palette_before,sizeof(palette_before));
   memcpy(capture->costume_palette_after,full->actor_palette+(size_t)actor_id*256,sizeof(palette_before));}
  }
 }else if(name_op){
  if(!full->actor_names){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_NAME;goto blocked;}
  if(values[0]<0 || (uint32_t)values[0]>=full->actor.state.actor_count){i.fault=S_BAD_ACTOR;goto fault;}
  ActorNameEntry before=full->actor_names[values[0]];
  ActorNameStatus status=actor_name_set(full->actor_names,full->actor.state.actor_count,values[0],version,dialect,false,&full->active_name_source,code,len,i.pc,i.payload_pc);
  if(status==AN_BAD_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
  if(status==AN_TRUNCATED){i.fault=S_TRUNCATED;goto fault;}
  if(status==AN_UNSUPPORTED){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_NAME;goto blocked;}
  if(status==AN_INVALID){i.fault=S_BAD_PC;goto fault;}
  if(capture && status==AN_CHANGED){capture->has_name_change=true;capture->name_actor=values[0];capture->name_before=before;capture->name_after=full->actor_names[values[0]];}
 }else if(palette_op){
  int32_t index=version==2?code[i.payload_pc]:values[0];
  ActorPaletteResult palette=actor_palette_set(&full->actor.state,version,values[0],index,values[1],full->actor_palette,full->actor_palette_count);
  if(palette.status==AP_BAD_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
  if(palette.status==AP_BAD_ARGUMENT || palette.status==AP_BAD_INDEX){i.fault=S_OPCODE;goto fault;}
  if(palette.status==AP_NEED_TABLE){full->actor_blocked_reason=3;full->actor_pending_needs=ACTOR_NEEDS_PALETTE;goto blocked;}
  if(capture && palette.status==AP_CHANGED){capture->has_palette_change=true;capture->palette_change=palette;}
 }else if(intrinsic_op){
  int32_t id=values[0];
  if(id<0 || id>UINT16_MAX || (full->object_table_known && (uint32_t)id>=full->object_tables.count)){i.fault=S_BAD_OBJECT;goto fault;}
  if(!full->object_table_known){full->intrinsic_blocked_reason=1;full->intrinsic_pending_needs=OBJECT_VISUAL_NEED_OBJECT_TABLE;goto blocked;}
  ObjectContextRuntime *context=full->object_context;
  if(!context){full->intrinsic_blocked_reason=1;full->intrinsic_pending_needs=OBJECT_VISUAL_NEED_LOCAL_TABLE;goto blocked;}
  ObjectContextBindings bindings={.owner=full->object_tables.owner,.state=full->object_tables.state,
   .table_count=full->object_tables.count,.owner_known=1,.state_known=1,
   .object_table_known=full->object_table_known,.local_table_known=1};
  ObjectVisualIntrinsicRequest request={.operation=i.handler_id==SCUMM_HANDLER_O2_SETSTATEINTRINSICON?OBJECT_VISUAL_INTRINSIC_ON:OBJECT_VISUAL_INTRINSIC_OFF,
   .object_id=id,.copy_protection_known=full->object_tables.count>0,.current_room_known=full->actor_enabled&&full->actor.state.room_context_known,
   .current_room=full->actor.state.current_room,.actor_room_generation=full->actor.state.room_generation,
   .object_context=context,.object_bindings=&bindings,.object_catalog=&full->object_catalog,.object_tables=full->object_tables,
   .resources=full->resource_context_enabled?&full->resource_runtime:NULL,.ui_context=full->ui_context,.camera_context=full->camera_context,
   .verify_bytes=full->intrinsic_verify,.validate_callsite=object_intrinsic_cpu_validate};
  request.callsite=(ObjectContextCallsite){.version=version,.dialect=dialect,.old_bundle=context->old_bundle,.operation=request.operation==OBJECT_VISUAL_INTRINSIC_ON?OI_SET_INTRINSIC_ON:OI_SET_INTRINSIC_OFF,.resolved_id=id,
   .view_id=full->view_id,.pc=i.pc,.next_pc=i.next,.slot=full->active_slot,.slot_generation=full->active_generation,.object_epoch=context->epoch};
  memcpy(request.callsite.code_sha256,full->active_code_sha256,65);memcpy(request.callsite.catalog_sha256,context->catalog_sha256,65);
  ObjectIntrinsicCpuCallsite live={.full=full,.cpu=cpu,.request=&request,.code=code,.size=len,.version=version,.dialect=dialect};request.validate_opaque=&live;
  ObjectVisualIntrinsicStage *stage=calloc(1,sizeof(*stage));if(!stage){i.fault=S_CAPACITY;goto fault;}
  ObjectVisualIntrinsicStatus status=object_visual_intrinsic_stage(&request,stage);
  if(status!=OBJECT_VISUAL_INTRINSIC_READY){uint32_t needs=stage->needs;object_visual_intrinsic_stage_clear(stage);free(stage);
   if(status==OBJECT_VISUAL_INTRINSIC_CAPACITY){i.fault=S_CAPACITY;goto fault;}
   if(status==OBJECT_VISUAL_INTRINSIC_INVALID || status==OBJECT_VISUAL_INTRINSIC_STALE){i.fault=S_BAD_OBJECT;goto fault;}
   if(needs&OBJECT_VISUAL_NEED_CALLSITE){i.fault=S_BAD_PC;goto fault;}
   full->intrinsic_blocked_reason=status==OBJECT_VISUAL_INTRINSIC_UNSUPPORTED?2:1;full->intrinsic_pending_needs=needs;goto blocked;}
  status=object_visual_intrinsic_apply(&request,stage);
  if(status!=OBJECT_VISUAL_INTRINSIC_READY){object_visual_intrinsic_stage_clear(stage);free(stage);i.fault=status==OBJECT_VISUAL_INTRINSIC_CAPACITY?S_CAPACITY:S_BAD_OBJECT;goto fault;}
  if(capture && full->capture_scene)capture->intrinsic_change=stage;else{object_visual_intrinsic_stage_clear(stage);free(stage);}
 }else if(elevation_op){
  bool set=i.handler_id==SCUMM_HANDLER_O2_SETACTORELEVATION;int32_t actor=set?values[0]:values[1];
  if(!full->actor_enabled){full->actor_blocked_reason=2;goto blocked;}
  if(actor<0 || (uint32_t)actor>=full->actor.state.actor_count){i.fault=S_BAD_ACTOR;goto fault;}
  ActorElevationContext *context=full->elevation_context;
  if(!context){full->actor_blocked_reason=5;goto blocked;}
  ActorElevationRequest request={.insn=i,.code=code,.code_size=len,.epoch=context->epoch,.generation=context->generation,
   .actor_epoch=full->actor.state.reset_epoch,.actor_generation=full->actor.state.actors[actor].generation,
   .actor_id=actor,.operand=set?values[1]:0,.set=set};
  request.source.kind=3;request.source.source_id=full->view_id;request.source.pc=i.pc;
  request.source.slot=full->active_slot;request.source.slot_generation=full->active_generation;
  memcpy(request.source.code_sha256,full->active_code_sha256,65);memcpy(request.source.catalog_sha256,context->catalog_sha256,65);
  ActorElevationCpuCallsite live={.full=full,.cpu=cpu,.code=code,.size=len,.version=version,.dialect=dialect};
  ActorElevationPlan plan;ActorElevationStatus status=actor_elevation_plan(context,&request,actor_elevation_cpu_validate,&live,&plan);
  if(status==AE_BAD_ACTOR){i.fault=S_BAD_ACTOR;goto fault;}
  if(status==AE_CAPACITY){i.fault=S_CAPACITY;goto fault;}
  if(status!=AE_READY){i.fault=S_BAD_PC;goto fault;}
  if(set){
   status=actor_elevation_commit(context,&request,actor_elevation_cpu_validate,&live,&plan);
   if(status!=AE_READY){i.fault=status==AE_CAPACITY?S_CAPACITY:S_BAD_PC;goto fault;}
   if(capture && plan.result.status==AQ_CHANGED){capture->has_elevation_change=true;capture->elevation_actor=actor;capture->elevation_change=plan.result;}
  }else{result=plan.result.value;write=true;through_write=true;}
 }else if(owner_query){
  ObjectOwnerQueryInput input={.version=version,.resolved_object_operand=values[1],
   .command_object_known=false,.owner_table_known=full->object_table_known,.tables=&full->object_tables};
  ObjectOwnerQueryResult query;ObjectOwnerQueryStatus status=object_owner_query(&input,&query);
  if(status==OBJECT_OWNER_QUERY_NEEDS_COMMAND_OBJECT){full->owner_query_blocked_reason=1;goto blocked;}
  if(status==OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE){full->owner_query_blocked_reason=2;goto blocked;}
  if(status==OBJECT_OWNER_QUERY_UNSUPPORTED || (status==OBJECT_OWNER_QUERY_BAD_CONTEXT && full->object_tables.count>UINT16_MAX)){full->owner_query_blocked_reason=3;goto blocked;}
  if(status!=OBJECT_OWNER_QUERY_VALUE){i.fault=S_BAD_OBJECT;goto fault;}
  result=query.owner_value;write=true;through_write=true;
 }else if(actor_query_supported){
  if(position_query && ((version==0 && values[1]<0)||(version>0 && values[1]<1))){
   result=0;write=true;through_write=true;
  }else{
  if(position_query && version==0 && values[1]>=256){i.fault=S_BAD_ACTOR;goto fault;}
  if(!full->actor_enabled){full->actor_blocked_reason=2;goto blocked;}
  ActorQueryResult query=actor_query(&full->actor.state,version,query_op,values[1],0,NULL,0);
  if(query.status==AQ_NEED_OBJECT){
   ObjectContextRuntime *context=full->object_context;
   if(!context){full->position_blocked_reason=1;full->position_pending_needs=OBJECT_POSITION_NEED_OBJECT_TABLE;goto blocked;}
   ObjectContextBindings bindings={.owner=full->object_tables.owner,.state=full->object_tables.state,
    .table_count=full->object_tables.count,.owner_known=1,.state_known=1,
    .object_table_known=full->object_tables.count>0,.local_table_known=1};
   OIContext objects;
   if(object_context_bind(context,&bindings,&objects)!=OBJECT_CONTEXT_OK){i.fault=S_BAD_OBJECT;goto fault;}
   ObjectPositionContext position={.version=version,.dialect=dialect,.old_bundle=context->old_bundle,
    .objects=&objects,.object_source=context,.actors=&full->actor.state};
   ObjectPositionResult resolved;
   ObjectPositionStatus status=object_position_get(&position,values[1],
    query_op==AQ_X?OBJECT_POSITION_X:OBJECT_POSITION_Y,&resolved);
   if(status==OBJECT_POSITION_NEEDS_CONTEXT||status==OBJECT_POSITION_UNSUPPORTED){
    full->position_blocked_reason=status==OBJECT_POSITION_UNSUPPORTED?3:(resolved.needs&OBJECT_POSITION_NEED_ACTOR_ROOM)?2:1;
    full->position_pending_needs=resolved.needs;goto blocked;}
   if(status!=OBJECT_POSITION_VALUE&&status!=OBJECT_POSITION_NOT_FOUND){i.fault=S_BAD_OBJECT;goto fault;}
   query.status=AQ_VALUE;query.value=resolved.value;
  }
  if(query.status==AQ_NEED_CONTEXT){full->actor_blocked_reason=2;goto blocked;}
  if(query.status!=AQ_VALUE){i.fault=S_BAD_ACTOR;goto fault;}
  result=query.value;write=true;through_write=true;
  }
 }else if(actor_op && i.handler_id==SCUMM_HANDLER_O_ANIMATEACTOR && version==0 && dialect==ACTOR_LOGIC_CLASSIC && full->v0_context){
  if(values[0]<0 || (uint32_t)values[0]>=full->actor.state.actor_count){i.fault=S_BAD_ACTOR;goto fault;}
  unsigned actor_id=values[0];ActorLogicActor *actor=&full->actor.state.actors[actor_id];
  if(values[1]!=0xfd && values[1]!=0xfe && !full->actor.state.room_context_known){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_ROOM_CONTEXT;goto blocked;}
  if(values[1]==0xff && (!full->actor_walk_scripts || full->actor_walk_scripts[actor_id])){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_WALK_SCRIPT;goto blocked;}
  size_t count=full->resource_runtime.catalog.entry_count;FullResourceEntry *resource=NULL;enum FullResourceStatus status=FULL_RESOURCE_ALREADY_RESIDENT;
  bool needs_resource=values[1]!=0xfd && values[1]!=0xfe && actor->room==full->actor.state.current_room && actor->costume;
  if(needs_resource){if(!full->resource_context_enabled){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
   memcpy(full->resource_shadow,full->resource_entries,count*sizeof(*full->resource_shadow));FullResourceCatalog catalog=full->resource_runtime.catalog;catalog.entries=full->resource_shadow;
   status=stage_costume_load(full,&catalog,version,actor->costume,&resource);
   if(status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
   if(status!=FULL_RESOURCE_OK && status!=FULL_RESOURCE_ALREADY_RESIDENT){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}}
  ActorV0AnimateRequest request={.reset_epoch=full->actor.state.reset_epoch,.actor_generation=actor->generation,.actor_id=values[0],.animation=values[1],.repeat_byte=(uint8_t)i.arg[2].value};
  request.source.kind=3;request.source.source_id=full->view_id;request.source.pc=i.pc;request.source.slot=full->active_slot;request.source.slot_generation=full->active_generation;
  memcpy(request.source.code_sha256,full->active_code_sha256,65);memcpy(request.source.catalog_sha256,full->actor.catalog_sha256,65);
  ActorV0AnimateResult staged=actor_v0_animate_stage(&full->actor.state,full->v0_context,&request,resource,full->costume_verify,capture && full->capture_scene);
  if(staged.status!=V0A_READY){if(staged.status==V0A_CAPACITY){i.fault=S_CAPACITY;goto fault;}if(staged.status==V0A_BAD_RESOURCE){i.fault=S_BAD_RESOURCE;goto fault;}full->actor_blocked_reason=4;full->actor_pending_needs=staged.status==V0A_NEED_WALK_SCRIPT?ACTOR_NEEDS_WALK_SCRIPT:staged.status==V0A_NEED_ROOM?ACTOR_NEEDS_ROOM_CONTEXT:ACTOR_NEEDS_COSTUME;goto blocked;}
  if(capture && full->capture_scene){capture->has_v0_animate_change=true;capture->v0_animate_change=staged;capture->v0_resource_loaded=needs_resource && status==FULL_RESOURCE_OK;
   if(resource){capture->v0_resource_view=resource->identity.view_id;capture->v0_resource_id=resource->id;memcpy(capture->v0_resource_sha256,staged.costume.request.resource_sha256,65);}}
  if(needs_resource && status==FULL_RESOURCE_OK){FullResourceEntry *original=costume_resource(full,actor->costume);if(original)original->resident=true;}
  *actor=staged.actor;full->v0_context->current[actor_id]=staged.extra;
 }else if(actor_op && i.handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR && version>0 && dialect==ACTOR_LOGIC_CLASSIC &&
          values[1]>=0 && (values[1]<244 || values[1]>255) && values[0]>=0 &&
          (uint32_t)values[0]<full->actor.state.actor_count){
  unsigned actor=values[0],frame;ActorLogicActor *live=&full->actor.state.actors[actor];
  if(!resolve_costume_frame(full,actor,(uint32_t)values[1]>>2,&frame)){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_FRAME;goto blocked;}
  if(frame==62){i.fault=S_OPCODE;goto fault;}
  if(live->costume && !full->actor.state.room_context_known){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_ROOM_CONTEXT;goto blocked;}
  if(live->costume && live->room==full->actor.state.current_room){
   if(!full->costume_context || full->actor.state.geometry_pending){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
   FullResourceEntry *resource=costume_resource(full,live->costume);ActorCostumeDecodeRequest request;bool loaded=false;
   costume_request(&request,full,version,actor,frame,live->facing,resource,i.pc);
   ActorCostumeBridgeResult result=run_costume_provider(full,&request,resource,false,true,&loaded);full->costume_status=result.status;
   if(result.status==ACB_BAD_RESOURCE || full->resource_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
   if(result.status==ACB_INVALID){i.fault=S_OPCODE;goto fault;}
   if(result.status!=ACB_CHANGED && result.status!=ACB_UNCHANGED){full->actor_blocked_reason=4;full->actor_pending_needs=result.status==ACB_NEED_FRAME?ACTOR_NEEDS_FRAME:ACTOR_NEEDS_COSTUME;goto blocked;}
   if(capture && full->capture_scene && result.status==ACB_CHANGED)capture_costume_result(capture,full,actor,&result,resource,1,loaded);
  }
 }else if(actor_op && i.handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR && version>0 && dialect==ACTOR_LOGIC_CLASSIC &&
          values[1]>=248 && values[1]<=251 && values[0]>=0 && (uint32_t)values[0]<full->actor.state.actor_count &&
          full->costume_context && full->actor.state.actors[values[0]].costume &&
          full->actor.state.actors[values[0]].facing!=(const uint16_t[]){270,90,180,0}[(unsigned)values[1]&3]){
  unsigned actor=values[0];ActorLogicActor *live=&full->actor.state.actors[actor];uint8_t moving=live->moving;
  FullResourceEntry *resource=costume_resource(full,live->costume);ActorCostumeDecodeRequest request;bool loaded=false;
  if(full->actor.state.geometry_pending){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_GEOMETRY;goto blocked;}
  unsigned old_direction=(unsigned)values[1]&3;bool needs_resource=false;
  const ActorCostumeLive *costume=&full->costume_context->current[actor];
  for(unsigned n=0;n<16;n++){
   uint16_t frame=costume->data.frame[n];
   if(frame!=UINT16_MAX && ((frame&3)!=old_direction || (frame>>2)!=costume->frame_byte)){needs_resource=true;break;}
  }
  costume_request(&request,full,version,actor,0,(const uint16_t[]){270,90,180,0}[old_direction],resource,i.pc);
  ActorCostumeBridgeResult result=run_costume_provider(full,&request,resource,true,needs_resource,&loaded);
  full->costume_status=result.status;
  if(result.status==ACB_BAD_RESOURCE || (needs_resource && full->resource_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX)){i.fault=S_BAD_RESOURCE;goto fault;}
  if(result.status==ACB_INVALID){i.fault=S_OPCODE;goto fault;}
  if(result.status!=ACB_CHANGED && result.status!=ACB_UNCHANGED){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
  live->moving &= (uint8_t)~4u;
  if(capture && full->capture_scene){
   capture->has_actor_change=true;
   if(moving!=live->moving)capture->actor_change.delta[capture->actor_change.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_MOVING,actor,moving,live->moving};
   if(result.facing_before!=result.facing_after)capture->actor_change.delta[capture->actor_change.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_FACING,actor,result.facing_before,result.facing_after};
   capture_costume_result(capture,full,actor,&result,resource,2,loaded);
  }
 }else if(actor_op && i.handler_id==SCUMM_HANDLER_O5_ANIMATEACTOR && version>0 && dialect==ACTOR_LOGIC_CLASSIC &&
          values[1]>=252 && values[1]<=255 && values[0]>=0 && (uint32_t)values[0]<full->actor.state.actor_count){
  unsigned actor=values[0],frame;ActorLogicActor *live=&full->actor.state.actors[actor];uint8_t moving=live->moving;
  if(!full->actor_stand_frames && !full->actor_redirect_frames){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_FRAME;goto blocked;}
  unsigned stand=full->actor_stand_frames?full->actor_stand_frames[actor]:full->actor_redirect_frames[(size_t)actor*5+2];
  if(!resolve_costume_frame(full,actor,stand,&frame)){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_FRAME;goto blocked;}
  if(frame==62){i.fault=S_OPCODE;goto fault;}
  if(!full->actor_walk_scripts || full->actor_walk_scripts[actor]){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_WALK_SCRIPT;goto blocked;}
  if(live->costume && !full->actor.state.room_context_known){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_ROOM_CONTEXT;goto blocked;}
  if(live->costume && live->room==full->actor.state.current_room){
   if(!full->costume_context || full->actor.state.geometry_pending){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_COSTUME;goto blocked;}
   FullResourceEntry *resource=costume_resource(full,live->costume);ActorCostumeDecodeRequest request;bool loaded=false;
   costume_request(&request,full,version,actor,frame,live->facing,resource,i.pc);
   ActorCostumeBridgeResult result=run_costume_provider(full,&request,resource,false,true,&loaded);full->costume_status=result.status;
   if(result.status==ACB_BAD_RESOURCE || full->resource_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
   if(result.status==ACB_INVALID){i.fault=S_OPCODE;goto fault;}
   if(result.status!=ACB_CHANGED && result.status!=ACB_UNCHANGED){full->actor_blocked_reason=4;full->actor_pending_needs=result.status==ACB_NEED_FRAME?ACTOR_NEEDS_FRAME:ACTOR_NEEDS_COSTUME;goto blocked;}
   if(capture && full->capture_scene && result.status==ACB_CHANGED)capture_costume_result(capture,full,actor,&result,resource,1,loaded);
  }
  live->moving=0;
  if(capture && full->capture_scene && moving){
   capture->has_actor_change=true;
   capture->actor_change.delta[capture->actor_change.delta_count++]=(ActorLogicDelta){ACTOR_FIELD_MOVING,actor,moving,0};
  }
 }else if(actor_op){
  FullActorRequest request={0};ActorLogicResult actor_result;
  request.source_size=len;request.actor.version=version;request.actor.dialect=dialect;
  request.actor.actor_id=values[0];request.actor.value=values[1];request.actor.extra=i.count>2?values[2]:0;
  request.actor.source.kind=3;request.actor.source.source_id=full->view_id;request.actor.source.pc=i.pc;
  request.actor.source.slot=full->active_slot;request.actor.source.slot_generation=full->active_generation;
  memcpy(request.actor.source.code_sha256,full->active_code_sha256,65);memcpy(request.actor.source.catalog_sha256,full->actor.catalog_sha256,65);
  request.actor.reset_epoch=full->actor.state.reset_epoch;request.actor.script_number_known=full->scheduler_enabled;request.actor.script_number=full->active_script;
  if(i.handler_id==SCUMM_HANDLER_O2_ACTOROPS)request.actor.op=i.subop==1?ACTOR_LOGIC_SOUND:ACTOR_LOGIC_TALK_COLOR;
  else if(i.handler_id==SCUMM_HANDLER_O2_WALKACTORTO)request.actor.op=ACTOR_LOGIC_WALK;
  else if(i.handler_id==SCUMM_HANDLER_O2_PUTACTOR)request.actor.op=ACTOR_LOGIC_PLACE;
  else request.actor.op=ACTOR_LOGIC_ANIMATE;
  ActorLogicStatus actor_status;
  if(i.handler_id==SCUMM_HANDLER_O2_WALKACTORTO && full->geometry_context &&
     values[0]>=0 && (uint32_t)values[0]<full->actor.state.actor_count &&
     full->actor.state.actors[values[0]].room==full->actor.state.current_room){
   const ActorGeometryContext *geometry=full->geometry_context;const FullResourceEntry *room=NULL;
   for(size_t n=0;n<full->resource_runtime.catalog.entry_count;n++){
    const FullResourceEntry *entry=&full->resource_entries[n];
    if(entry->kind==FULL_RESOURCE_ROOM && entry->id==geometry->resource_id){room=entry;break;}
   }
   if(full->actor.state.last_request_id==UINT64_MAX){i.fault=S_COUNTER_EXHAUSTED;goto fault;}
   request.actor.request_id=full->actor.state.last_request_id+1;
   ActorGeometryGame game=full->actor.game==FULL_ACTOR_MANIAC?ACTOR_GAME_MANIAC:ACTOR_GAME_OTHER;
   actor_status=actor_geometry_walk(&full->actor.state,geometry,&request.actor,room,
       full->geometry_verify,NULL,full->vars,full->variable_count,game,&actor_result);
   if(actor_status==ACTOR_LOGIC_INVALID){full->actor_blocked_reason=4;full->actor_pending_needs=ACTOR_NEEDS_GEOMETRY;goto blocked;}
  }else actor_status=full_actor_apply(&full->actor,&request,&actor_result);
  if(actor_status==ACTOR_LOGIC_INVALID){i.fault=S_BAD_ACTOR;goto fault;}
  if(actor_status==ACTOR_LOGIC_PENDING){full->actor_blocked_reason=4;full->actor_pending_needs=actor_result.needs;goto blocked;}
  if(capture && actor_status==ACTOR_LOGIC_CHANGED){capture->has_actor_change=true;capture->actor_change=actor_result;}
 }else if(delay){
  FullTimeIdentity identity={full->view_id,full->view_id,full->active_generation};
  FullTimeState timer;FullTimeRequest request={.version=version,.dialect=dialect,.identity=identity};
  if(full_time_state_init(&timer,version,dialect,FULL_TIME_RUNNING,0,identity)!=FULL_TIME_OK)goto blocked;
  if(i.handler_id==SCUMM_HANDLER_O2_DELAY){request.encoding=FULL_TIME_DELAY_COMPLEMENT24;request.raw24=(uint32_t)values[0]|((uint32_t)values[1]<<8)|((uint32_t)values[2]<<16);}
  else{request.encoding=FULL_TIME_DELAY_VARIABLE;request.resolved_value=values[0];}
  FullTimeResult timed=full_time_set_delay(&timer,&request);
  if(timed.code!=FULL_TIME_OK)goto blocked;
  full->prepared_delay=timer.delay;full->delay_prepared=true;
 }else if(resource_op){
  if(full->resource_status==FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX){i.fault=S_BAD_RESOURCE;goto fault;}
  if(!full->resource_prepared)goto blocked;
 }
 else if(script_query){result=full->script_running?1:0;write=true;through_write=true;}
 else if(object_supported){
  if(values[0]<0 || values[0]>65535 ||
     (full->object_tables.count && (uint32_t)values[0]>=full->object_tables.count)){i.fault=S_BAD_OBJECT;goto fault;}
  ObjectLogicDelta delta;
  ObjectLogicStatus status=object_logic_apply(version,(uint16_t)values[0],&full->object_catalog,
      &full->object_tables,OBJECT_LOGIC_STATE,
      object_op.write?(object_op.set?OBJECT_LOGIC_OR:OBJECT_LOGIC_CLEAR):OBJECT_LOGIC_READ,
      object_op.bit,&delta);
  if(status==OBJECT_LOGIC_INVALID){i.fault=S_BAD_OBJECT;goto fault;}
  if(status==OBJECT_LOGIC_MISSING)goto blocked;
  if(object_op.write && capture && status==OBJECT_LOGIC_CHANGED){capture->has_object_change=1;capture->object_change=delta;}
  if(!object_op.write)cond=object_op.zero_test?(delta.before&object_op.bit)!=0:(delta.before&object_op.bit)==0;
 }else switch(i.op){
 case S_NOP:case S_STOP:case S_YIELD:break;
 case S_START_SCRIPT:
  if(!full->scheduler_enabled || !full->start_prepared) goto blocked;
  break;
 case S_STOP_SCRIPT:case S_CHAIN_SCRIPT:
  if(!full->scheduler_enabled || !full->lifecycle_prepared) goto blocked;
  break;
 case S_RANGE:
  range_count=i.arg[1].value;
  if(range_count>full->variable_count-dest)goto badvar;
  for(unsigned n=0;n<range_count;n++){
   unsigned offset=i.payload_pc+n*i.subop;uint32_t raw=code[offset];
   if(i.subop==2)raw|=(uint32_t)code[offset+1]<<8;
   int32_t value=i.subop==2 && raw>=0x8000?(int32_t)raw-65536:(int32_t)raw;
   range_values[n]=write_value(full,dest+n,value);
  }
  break;
 case S_MOVE:result=values[1];write=true;through_write=true;break;
 case S_ADD:result=wrap32((uint32_t)values[0]+(uint32_t)values[1]);write=true;break;
 case S_SUB:result=wrap32((uint32_t)values[0]-(uint32_t)values[1]);write=true;break;
 case S_INC:case S_DEC:{
  int32_t old;if(!read_var(version,full,dest,&old))goto badvar;
  values[0]=old;
  result=wrap32((uint32_t)old+(i.op==S_INC?1u:UINT32_MAX));write=true;through_write=true;break;}
 case S_MOVE_IND:case S_ADD_IND:case S_SUB_IND:{
  int32_t index=full->vars[dest];if(index<0||(uint32_t)index>=full->variable_count)goto badvar;
  dest=(unsigned)index;
  if(i.op==S_MOVE_IND){result=values[1];through_write=true;}
  else if(i.op==S_ADD_IND)result=wrap32((uint32_t)full->vars[dest]+(uint32_t)values[1]);
  else result=wrap32((uint32_t)full->vars[dest]-(uint32_t)values[1]);
  write=true;break;}
 case S_SET_BIT_VAR:{
  uint32_t bit=(uint32_t)i.arg[0].value+(uint8_t)values[1];dest=bit>>4;
  if(dest>=full->variable_count)goto badvar;
  uint32_t current=(uint32_t)full->vars[dest],flag=1u<<(bit&15);
  result=wrap32(values[2]?current|flag:current&~flag);write=true;break;}
 case S_GET_BIT_VAR:{
  uint32_t bit=(uint32_t)i.arg[1].value+(uint8_t)values[2],index=bit>>4;
  if(index>=full->variable_count)goto badvar;
  result=((uint32_t)full->vars[index]>>(bit&15))&1u;write=true;through_write=true;break;}
 case S_JUMP:cond=false;break;
 case S_EQ:cond=(uint16_t)values[0]==(uint16_t)values[1];break;
 case S_NE:cond=(uint16_t)values[0]!=(uint16_t)values[1];break;
 case S_ZERO:cond=values[0]==0;break;
 case S_NONZERO:cond=values[0]!=0;break;
 case S_GE:cond=(uint16_t)values[1]>=(uint16_t)values[0];break;
 case S_LE:cond=(uint16_t)values[1]<=(uint16_t)values[0];break;
 case S_LT:cond=(uint16_t)values[1]<(uint16_t)values[0];break;
 case S_GT:cond=(uint16_t)values[1]>(uint16_t)values[0];break;
 default:goto blocked;
 }
 if(!cond){if(i.target<0||(uint32_t)i.target>=len){i.fault=S_BAD_BRANCH;goto fault;}next=(uint32_t)i.target;}
 if(range_count){
  if(capture){capture->write_count=range_count;capture->has_destination=1;capture->destination=dest;
   capture->before=full->vars[dest];capture->after=range_values[0];}
  for(unsigned n=0;n<range_count;n++){
   if(capture)capture->writes[n]=(ScummTxnWrite){dest+n,full->vars[dest+n],range_values[n]};
   full->vars[dest+n]=range_values[n];
  }
 }
 if(write){
  if(through_write)result=write_value(full,dest,result);
  if(capture){capture->has_destination=1;capture->destination=dest;capture->before=full->vars[dest];capture->after=result;
   capture->write_count=1;capture->writes[0]=(ScummTxnWrite){dest,full->vars[dest],result};}
  full->vars[dest]=result;
 }
 refresh_ego(full);
 cpu->pc=next;++cpu->retired;cpu->status=i.op==S_STOP?S_RETURN:(i.op==S_YIELD||delay)?S_WAIT:S_RUNNING;
 if(capture){capture->insn=i;capture->resolved_count=i.count;memcpy(capture->resolved,values,sizeof(values));capture->branch_taken=!cond;}
 return true;
badvar:i.fault=S_BAD_VAR;
fault:cpu->status=S_FAULT;cpu->fault=i.fault;cpu->fault_opcode=i.opcode;return false;
blocked:cpu->status=S_BLOCKED;cpu->fault_opcode=i.opcode;return false;
}
