/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "v0_bitvars_events.h"
#include <string.h>
bool v0_bits_events(ScummTxnBatch *batch,const V0BitsContext *bits,const V0BitsPlan *p,V0BitsVerify verify,void *opaque)
{
 if(!batch||!bits||!p||!verify||!p->is_set||p->old_byte==p->new_byte||p->request.generation==UINT64_MAX||
    bits->epoch!=p->request.epoch||bits->generation!=p->request.generation+1||
    batch->identity.source_kind!=3||batch->identity.pc!=p->request.insn.pc||batch->identity.source_id!=p->request.view_id||
    batch->identity.slot!=p->request.slot||batch->identity.slot_generation!=p->request.slot_generation||
    memcmp(batch->identity.code_sha256,p->request.code_sha256,65)||!verify(&p->request,opaque))return false;
 for(unsigned n=0;n<V0_BITS_BYTES;n++)if(bits->current[n]!=(n==p->flag?p->new_byte:p->before[n]))return false;
 V0BitsContext before=*bits;memcpy(before.current,p->before,V0_BITS_BYTES);before.generation=p->request.generation;
 V0BitsPlan fresh;if(v0_bits_plan(&before,&p->request,verify,opaque,&fresh)!=V0_BITS_OK||memcmp(&fresh,p,sizeof fresh))return false;
 ScummChange value={.domain=SCUMM_CHANGE_V0_BITS,.field=1,.subject=p->flag,.before=p->old_byte,.after=p->new_byte};
 memcpy(value.source_sha256,bits->catalog_sha256,65);(void)scumm_txn_change(batch,&value);return true;
}
