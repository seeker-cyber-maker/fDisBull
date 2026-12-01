/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_elevation_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool actor_elevation_cpu_validate(const ActorElevationRequest *q,void *opaque)
{
 const ActorElevationCpuCallsite *l=opaque;ScummInsn i;int32_t actor,operand=0;
 if(!q||!l||!l->full||!l->cpu||!l->code||!l->full->elevation_context||
    l->full->elevation_context->version!=l->version||l->full->elevation_context->dialect!=l->dialect||
    l->cpu->pc!=q->insn.pc||q->code!=l->code||q->code_size!=l->size||
    q->source.kind!=3||q->source.source_id!=l->full->view_id||q->source.pc!=l->cpu->pc||
    q->source.slot!=l->full->active_slot||q->source.slot_generation!=l->full->active_generation||
    memcmp(q->source.code_sha256,l->full->active_code_sha256,65)||
    memcmp(q->source.catalog_sha256,l->full->elevation_context->catalog_sha256,65)||
    !scumm_full_decode(l->version,l->dialect,l->code,l->size,l->cpu->pc,l->full,&i)||
    i.handler_id!=q->insn.handler_id||i.opcode!=q->insn.opcode||i.next!=q->insn.next||i.count!=q->insn.count||i.count!=2)return false;
 for(unsigned n=0;n<i.count;n++)if(i.arg[n].kind!=q->insn.arg[n].kind||i.arg[n].value!=q->insn.arg[n].value||i.arg[n].width!=q->insn.arg[n].width)return false;
 if(q->set){
  if(i.handler_id!=SCUMM_HANDLER_O2_SETACTORELEVATION||!scumm_full_resolve(l->version,l->full,&i.arg[0],&actor)||!scumm_full_resolve(l->version,l->full,&i.arg[1],&operand))return false;
 }else{
  if(i.handler_id!=SCUMM_HANDLER_O2_GETACTORELEVATION||i.arg[0].kind!=S_DEST||!scumm_full_resolve(l->version,l->full,&i.arg[1],&actor))return false;
 }
 return actor==q->actor_id&&operand==q->operand;
}
