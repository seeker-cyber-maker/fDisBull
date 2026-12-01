/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "set_box_flags_events.h"
#include <string.h>
bool box_flags_events(ScummTxnBatch *batch,const ActorGeometryContext *geometry,const ActorLogicState *actor,const FullResourceEntry *room,const BoxFlagsPlan *p,BoxFlagsVerify verify,void *opaque,ActorGeometryVerifyRoom digest,void *digest_opaque)
{
 if(!batch||!geometry||!actor||!room||!p||!verify||!digest||!p->changed||p->index>=p->before.box_count||
    batch->identity.source_kind!=3||batch->identity.pc!=p->request.insn.pc||batch->identity.source_id!=p->request.view_id||
    batch->identity.slot!=p->request.slot||batch->identity.slot_generation!=p->request.slot_generation||
    memcmp(batch->identity.code_sha256,p->request.code_sha256,65))return false;
 ActorGeometryContext after=p->before;after.flags[p->index]=p->after_flag;if(memcmp(&after,geometry,sizeof after))return false;
 BoxFlagsPlan fresh;if(box_flags_plan(&p->before,actor,room,&p->request,verify,opaque,digest,digest_opaque,&fresh)!=BOX_FLAGS_OK||memcmp(&fresh,p,sizeof fresh))return false;
 ScummChange value={.domain=SCUMM_CHANGE_GEOMETRY,.field=1,.subject=p->index,.source_id=geometry->resource_view_id,.before=p->before_flag,.after=p->after_flag};
 memcpy(value.source_sha256,geometry->resource_sha256,65);(void)scumm_txn_change(batch,&value);return true;
}
