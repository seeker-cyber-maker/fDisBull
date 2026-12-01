/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_complement_callsite.h"
#include "verb_declaration.h"
#include "handler_registry.h"
#include <string.h>
bool verb_complement_cpu_validate(const VerbComplementRequest *q,void *opaque)
{
 const VerbComplementCpuCallsite *l=opaque;const ScummCodeView *view;const uint8_t *bound;ScummInsn actual;
 if(!q||!l||!l->full||!l->cpu||!l->code||!l->full->verb_authority||!l->full->verb_declaration||!l->full->verb_complement||
    l->full->verb_authority->version!=l->version||!l->full->verb_complement->full_authority||l->full->verb_authority->runtime!=l->full->live_runtime||l->full->verb_authority->provenance!=l->full->verb_provenance||
    l->full->verb_authority->views!=l->full->live_view_registry||l->full->verb_complement->runtime!=l->full->live_runtime||
    l->full->verb_complement->provenance!=l->full->verb_provenance||l->full->verb_complement->views!=l->full->live_view_registry||
    !(view=scumm_view_get(l->full->live_view_registry,q->view_id))||!view->resource||view->resource->version!=l->version||
    view->resource->dialect!=l->dialect||view->body_size!=l->size||!scumm_view_read(view,0,l->size,&bound)||bound!=l->code||
    q->code!=l->code||q->code_size!=l->size||memcmp(view->body_sha256,q->code_sha256,65)||
    memcmp(q->code_sha256,l->full->active_code_sha256,65)||memcmp(q->catalog_sha256,l->full->verb_authority->catalog_sha256,65)||
    memcmp(&q->profile,&l->full->verb_declaration->profile,sizeof q->profile)||q->profile.version!=l->version||q->profile.dialect!=l->dialect||
    q->view_id!=l->full->view_id||q->slot!=l->full->active_slot||q->slot_generation!=l->full->active_generation||
    (l->postcommit?(l->before_retired==UINT64_MAX||l->cpu->retired!=l->before_retired+1||l->cpu->pc!=q->insn.next):l->cpu->pc!=q->insn.pc)||
    !scumm_full_decode(l->version,l->dialect,l->code,l->size,q->insn.pc,l->full,&actual)||actual.handler_id!=SCUMM_HANDLER_O2_VERBOPS||
    actual.fault||actual.pc!=q->insn.pc||actual.next!=q->insn.next||actual.size!=q->insn.size||actual.opcode!=q->insn.opcode||
    actual.subop!=q->insn.subop||actual.handler_id!=q->insn.handler_id||actual.count!=q->insn.count||actual.count!=q->resolved_count||
    actual.payload_pc!=q->insn.payload_pc||actual.payload_size!=q->insn.payload_size)return false;
 for(size_t n=0;n<actual.count;n++){
  int32_t resolved;if(actual.arg[n].kind!=q->insn.arg[n].kind||actual.arg[n].width!=q->insn.arg[n].width||actual.arg[n].value!=q->insn.arg[n].value||
      !scumm_full_resolve(l->version,l->full,&actual.arg[n],&resolved)||resolved!=q->resolved[n])return false;
 }
 return true;
}
