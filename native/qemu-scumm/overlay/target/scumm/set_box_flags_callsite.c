/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "set_box_flags_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool box_flags_cpu_validate(const BoxFlagsRequest *q,void *opaque)
{
 const BoxFlagsCpuCallsite *l=opaque;const ScummCodeView *view;const uint8_t *bound;ScummInsn actual;
 if(!q||!l||!l->full||!l->cpu||!l->code||!l->full->actor_enabled||!l->full->geometry_context||
    !(view=scumm_view_get(l->full->live_view_registry,q->view_id))||!view->resource||view->resource->version!=l->version||
    view->resource->dialect!=l->dialect||view->body_size!=l->size||!scumm_view_read(view,0,l->size,&bound)||bound!=l->code||
    q->code!=l->code||q->code_size!=l->size||q->version!=l->version||q->dialect!=l->dialect||
    memcmp(view->body_sha256,q->code_sha256,65)||memcmp(q->code_sha256,l->full->active_code_sha256,65)||
    memcmp(q->catalog_sha256,l->full->actor.catalog_sha256,65)||q->view_id!=l->full->view_id||q->slot!=l->full->active_slot||
    q->slot_generation!=l->full->active_generation||q->actor_epoch!=l->full->actor.state.reset_epoch||
    (l->postcommit?(l->retired==UINT64_MAX||l->cpu->retired!=l->retired+1||l->cpu->pc!=q->insn.next):(l->cpu->pc!=q->insn.pc||l->cpu->retired!=l->retired))||
    !scumm_full_decode(l->version,l->dialect,l->code,l->size,q->insn.pc,l->full,&actual)||actual.handler_id!=SCUMM_HANDLER_O3_SETBOXFLAGS||
    actual.count!=q->resolved_count||memcmp(&actual,&q->insn,sizeof actual))return false;
 for(size_t n=0;n<actual.count;n++){int32_t value;if(!scumm_full_resolve(l->version,l->full,&actual.arg[n],&value)||value!=q->resolved[n])return false;}
 return true;
}
