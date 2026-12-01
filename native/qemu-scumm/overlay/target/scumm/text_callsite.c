/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool text_source_from_view(const ScummCodeView *view,uint32_t id,TextLogicSource *out){
 if(!view||!view->resource||!id||!out||view->body_offset>view->resource->size||
    view->body_size>view->resource->size-view->body_offset)return false;
 TextLogicSource source={.kind=3,.resource_kind=view->resource->kind,.id=id,
  .resource_id=view->resource->id,.entry_id=view->entry_id,
  .body_offset=view->body_offset,.body_size=view->body_size};
 memcpy(source.code_sha256,view->body_sha256,sizeof(source.code_sha256));
 memcpy(source.resource_sha256,view->resource->sha256,sizeof(source.resource_sha256));
 *out=source;return true;
}
static bool same_insn(const ScummInsn *a,const ScummInsn *b){
 if(a->pc!=b->pc||a->next!=b->next||a->target!=b->target||a->size!=b->size||
 a->payload_size!=b->payload_size||a->payload_pc!=b->payload_pc||a->handler_id!=b->handler_id||
 a->opcode!=b->opcode||a->count!=b->count||a->op!=b->op||a->fault!=b->fault||
 a->conditional!=b->conditional||a->subop!=b->subop||a->framing!=b->framing||a->alt_count!=b->alt_count)return false;
 for(unsigned n=0;n<a->count;n++)if(a->arg[n].kind!=b->arg[n].kind||a->arg[n].width!=b->arg[n].width||a->arg[n].value!=b->arg[n].value)return false;
 for(unsigned n=0;n<a->alt_count;n++)if(a->alt[n].condition!=b->alt[n].condition||a->alt[n].fault!=b->alt[n].fault||a->alt[n].size!=b->alt[n].size||a->alt[n].next!=b->alt[n].next)return false;
 return true;
}
bool text_cpu_validate_base(const TextPrintRequest *q,void *opaque){
 const TextCpuCallsite *live=opaque;if(!q||!live||!live->full||!live->code)return false;
 ScummFullState *f=live->full;const TextLogicSource *a=&q->source,*b=&f->active_text_source;
 if(!f->text_context||q->version!=live->version||q->dialect!=live->dialect||
 q->code!=live->code||q->code_size!=live->size||q->insn.pc!=live->pc||q->epoch!=f->text_context->current.epoch||
 q->slot!=f->active_slot||q->slot_generation!=f->active_generation||q->screen_width!=f->text_context->screen_width||
 q->plain_conversion_profile!=f->text_context->plain_conversion_profile||q->enhancements_disabled!=f->text_context->enhancements_disabled||
 q->translation_disabled!=f->text_context->translation_disabled||
 (q->variables&&(q->variables!=f->vars||q->variable_count!=f->variable_count))||
 (!q->variables&&q->variable_count)||a->kind!=b->kind||a->resource_kind!=b->resource_kind||
 a->id!=b->id||a->resource_id!=b->resource_id||a->entry_id!=b->entry_id||a->body_offset!=b->body_offset||a->body_size!=b->body_size||
 memcmp(a->code_sha256,b->code_sha256,65)||memcmp(a->resource_sha256,b->resource_sha256,65))return false;
 ScummInsn decoded;if(!scumm_full_decode(live->version,live->dialect,live->code,live->size,live->pc,f,&decoded)||!same_insn(&decoded,&q->insn))return false;
 int32_t actor;
 if(decoded.handler_id==SCUMM_HANDLER_O5_PRINTEGO||decoded.handler_id==SCUMM_HANDLER_O_PRINTEGO){
  if(!f->variable_count)return false;actor=f->vars[0];
 }else if(!decoded.count||!scumm_full_resolve(live->version,f,&decoded.arg[0],&actor))return false;
 return actor==q->resolved_actor;
}
bool text_cpu_validate_callsite(const TextPrintRequest *q,void *opaque){
 if(!text_cpu_validate_base(q,opaque))return false;
 ScummFullState *f=((const TextCpuCallsite *)opaque)->full;
 if(!f->actor_enabled||!f->actor.state.actors||
 memcmp(f->text_context->catalog_sha256,f->actor.catalog_sha256,65)||
 f->actor.state.reset_epoch!=f->text_context->current.epoch||
 q->room_known!=f->actor.state.room_context_known||q->current_room!=f->actor.state.current_room||
 q->actor_count!=f->actor.state.actor_count||!q->actor_rooms)return false;
 for(unsigned n=0;n<q->actor_count;n++)if(q->actor_rooms[n]!=f->actor.state.actors[n].room)return false;
 int32_t actor=q->resolved_actor;
 unsigned id=(uint8_t)(uint32_t)actor;
 return id>=q->actor_count || q->actor_generation==f->actor.state.actors[id].generation;
}
