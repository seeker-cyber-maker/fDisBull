/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "v0_bitvars_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool v0_bits_cpu_validate(const V0BitsRequest *q,void *opaque)
{
 const V0BitsCpuCallsite *l=opaque;const ScummCodeView *view;const uint8_t *bound;ScummInsn actual;
 if(!q||!l||!l->full||!l->cpu||!l->code||!l->full->v0_bits_context||
    !(view=scumm_view_get(l->full->live_view_registry,q->view_id))||!view->resource||view->resource->version!=0||view->resource->dialect!=SCUMM_DIALECT_CLASSIC||
    view->body_size!=l->size||!scumm_view_read(view,0,l->size,&bound)||bound!=l->code||q->code!=l->code||q->code_size!=l->size||
    memcmp(view->body_sha256,q->code_sha256,65)||memcmp(q->code_sha256,l->full->active_code_sha256,65)||
    memcmp(q->catalog_sha256,l->full->v0_bits_context->catalog_sha256,65)||q->view_id!=l->full->view_id||q->slot!=l->full->active_slot||
    q->slot_generation!=l->full->active_generation||
    (l->postcommit?(l->retired==UINT64_MAX||l->cpu->retired!=l->retired+1||l->cpu->pc!=q->insn.next):(l->cpu->pc!=q->insn.pc||l->cpu->retired!=l->retired))||
    !scumm_full_decode(0,SCUMM_DIALECT_CLASSIC,l->code,l->size,q->insn.pc,l->full,&actual)||
    (actual.handler_id!=SCUMM_HANDLER_O_SETBITVAR&&actual.handler_id!=SCUMM_HANDLER_O_GETBITVAR)||
    actual.count!=q->resolved_count||memcmp(&actual,&q->insn,sizeof actual))return false;
 for(size_t n=0;n<actual.count;n++){int32_t resolved;if(!scumm_full_resolve(0,l->full,&actual.arg[n],&resolved)||resolved!=q->resolved[n])return false;}
 return true;
}
