/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_print.h"
#include "text_convert.h"
#include "handler_registry.h"
#include <limits.h>
#include <string.h>
/* Pinned script_v0.cpp:373-407,866-874; script_v2.cpp:368-447;
 * script_v5.cpp:1945-1967; actor.cpp:3450-3480; string.cpp:1388-1521.
 * This is a staged safe boundary: source instructions are not retired when a
 * required later effect is unavailable, even if source would have begun work. */
static bool source_equal(const TextLogicSource *a,const TextLogicSource *b){return a->kind==b->kind&&a->resource_kind==b->resource_kind&&a->id==b->id&&a->resource_id==b->resource_id&&a->entry_id==b->entry_id&&a->body_offset==b->body_offset&&a->body_size==b->body_size&&!memcmp(a->code_sha256,b->code_sha256,65)&&!memcmp(a->resource_sha256,b->resource_sha256,65);}
static bool state_equal(const TextPrintState *a,const TextPrintState *b){return a->epoch==b->epoch&&a->generation==b->generation&&a->actor_to_print==b->actor_to_print&&a->xpos==b->xpos&&a->ypos==b->ypos&&a->right==b->right&&a->center==b->center&&a->overhead==b->overhead&&!memcmp(a->charset,b->charset,512)&&a->has_source==b->has_source&&(!a->has_source||(source_equal(&a->source,&b->source)&&a->instruction_pc==b->instruction_pc&&a->text_start==b->text_start&&a->text_size==b->text_size&&a->source_slot==b->source_slot&&a->source_slot_generation==b->source_slot_generation));}
TextPrintStatus text_print_plan(const TextPrintState *s,const TextPrintRequest *q,TextPrintVerify verify,void *opaque,TextPrintPlan *out){
 if(!s||!q||!out||!verify)return TP_INVALID;
 TextPrintPlan p={.status=TP_INVALID,.before=*s,.after=*s};const ScummInsn *i=&q->insn;
 if(q->version>2||q->dialect!=TEXT_CLASSIC||!q->enhancements_disabled||!q->translation_disabled||!q->plain_conversion_profile){p.status=TP_NEEDS_PROFILE;goto done;}
 if(q->source.kind!=3||!q->code||q->code_size!=q->source.body_size||q->code_size>65536||q->epoch!=s->epoch||
    i->fault||i->pc>=q->code_size||i->next>q->code_size||i->next<=i->pc||i->size!=i->next-i->pc||
    i->payload_pc<=i->pc||i->payload_pc>=i->next||q->code[i->pc]!=i->opcode||
    (i->handler_id!=SCUMM_HANDLER_O5_PRINT&&i->handler_id!=SCUMM_HANDLER_O5_PRINTEGO&&
     i->handler_id!=SCUMM_HANDLER_O_PRINT&&i->handler_id!=SCUMM_HANDLER_O_PRINTEGO)||
    (q->version>0&&(i->handler_id==SCUMM_HANDLER_O_PRINT||i->handler_id==SCUMM_HANDLER_O_PRINTEGO))||
    !verify(q,opaque)){p.status=TP_STALE;goto done;}
 if(!q->screen_width||q->screen_width>32768){p.status=TP_NEEDS_PROFILE;goto done;}
 uint8_t actor=(uint8_t)(uint32_t)q->resolved_actor;
 if(actor==255){p.status=TP_NEEDS_NARRATOR;goto done;}
 if(!q->room_known||!q->actor_rooms||!q->actor_count){p.status=TP_NEEDS_ACTOR;goto done;}
 if(actor>=q->actor_count){p.status=TP_BAD_ACTOR;goto done;}
 if(q->actor_rooms[actor]==q->current_room){p.status=TP_NEEDS_IN_ROOM_TALK;goto done;}
 TextLogicRequest scan={.source=q->source,.version=q->version,.dialect=TEXT_CLASSIC,.format=TEXT_PARSE_STRING,
  .bytes=q->code,.size=q->code_size,.start=i->payload_pc,.instruction_pc=i->pc};
 TextLogicToken tokens[512];TextLogicResult result;TextLogicStatus t=text_logic_scan(&scan,tokens,512,&result);
 if(t!=TEXT_LOGIC_OK){p.status=t==TEXT_LOGIC_CAPACITY?TP_CAPACITY:TP_INVALID;goto done;}
 if(result.next_pc!=i->next||i->payload_size!=(q->version?result.encoded_size:result.encoded_size-1)){p.status=TP_STALE;goto done;}
 /* Controls 4 and 7 use live variables; controls 5 and 6 use a source-bound name
  * callback. Other control families remain explicit dependencies. */
 for(size_t n=0;n<result.token_count;n++)
  if(tokens[n].kind==TEXT_CONTROL&&tokens[n].value!=4&&tokens[n].value!=5&&tokens[n].value!=6&&tokens[n].value!=7){p.status=TP_NEEDS_CONTROL;goto done;}
 TextConvertRequest convert={.text=scan,.plain_conversion_profile=q->plain_conversion_profile,
  .charset_before=s->charset,.variables=q->variables,.variable_count=q->variable_count,
  .expand_name=q->expand_name,.expand_opaque=q->expand_opaque};
 TextConvertResult converted;TextConvertStatus converted_status=text_convert_plan(&convert,&converted);
 if(converted_status!=TC_READY){p.status=converted_status==TC_BAD_VARIABLE?TP_BAD_VARIABLE:
  converted_status==TC_NEEDS_VARIABLE?TP_NEEDS_VARIABLE:converted_status==TC_NEEDS_NAME?TP_NEEDS_NAME:
  (converted_status==TC_NEEDS_CONTROL||converted_status==TC_NEEDS_VERB)?TP_NEEDS_CONTROL:
  converted_status==TC_BAD_ACTOR?TP_BAD_NAME_ACTOR:converted_status==TC_STALE?TP_NAME_STALE:
  converted_status==TC_CAPACITY?TP_CAPACITY:TP_INVALID;goto done;}
 p.name_authority_used=converted.name_authority_used;memcpy(p.name_authority_sha256,converted.name_authority_sha256,65);
 memcpy(p.after.charset,converted.charset,sizeof p.after.charset);
 p.after.actor_to_print=actor;p.after.xpos=0;p.after.ypos=0;p.after.right=(int16_t)(q->screen_width-1);
 p.after.center=false;p.after.overhead=false;p.after.has_source=true;p.after.source=q->source;p.after.instruction_pc=i->pc;
 p.after.text_start=i->payload_pc;p.after.text_size=result.encoded_size;p.after.source_slot=q->slot;p.after.source_slot_generation=q->slot_generation;
 if(s->generation==UINT64_MAX){p.status=TP_CAPACITY;goto done;}p.after.generation=s->generation+1;p.status=TP_READY;
done:if(p.status!=TP_READY)p.after=p.before;*out=p;return p.status;
}
TextPrintStatus text_print_commit(TextPrintState *s,const TextPrintRequest *q,TextPrintVerify verify,void *opaque,const TextPrintPlan *p){
 if(!s||!q||!verify||!p||p->status!=TP_READY)return TP_INVALID;
 if(!state_equal(s,&p->before))return TP_STALE;
 TextPrintPlan fresh;if(text_print_plan(s,q,verify,opaque,&fresh)!=TP_READY||!state_equal(&fresh.after,&p->after)||
    fresh.name_authority_used!=p->name_authority_used||memcmp(fresh.name_authority_sha256,p->name_authority_sha256,65))return TP_STALE;
 *s=fresh.after;return TP_READY;
}
