/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/transaction.h"
#include <assert.h>
#include <string.h>

int main(void)
{
 ScummTxnRecord records[2];ScummChange changes[1];ScummTxnBatch batch;
 ScummTxnJournal journal={.records=records,.capacity=2,.generation=7};
 ScummTxnIdentity id={.operation_id=5,.slot_generation=4,.retired=9,
                      .pc=3,.next_pc=5,.source_id=2,.slot=1,.size=1,
                      .source_kind=1,.opcode=0x70,.phase=SCUMM_TXN_RETIRED};
 ScummChange change={.domain=SCUMM_CHANGE_CONTROL,.field=1,.before=0,.after=11};
 assert(scumm_txn_begin(&batch,3,&id,changes,1));
 assert(scumm_txn_change(&batch,&change));
 assert(!scumm_txn_change(&batch,&change));
 assert(scumm_txn_commit(&journal,&batch));
 assert(journal.count==2 && journal.eligible[0]==1 && journal.eligible[1]==2);
 assert(journal.stored[0]==1 && journal.stored[1]==1 && journal.dropped[1]==1);
 assert(records[0].channel==0 && records[1].channel==1);
 assert(records[0].selected_mask==3 && records[0].scene_total==2);
 assert(records[0].scene_staged==1 && records[0].scene_stored==1 && records[0].scene_truncated);
 assert(records[1].scene_ordinal==0 && records[1].scene_total==2);
 assert(records[1].identity.slot_generation==4 && records[1].generation==7);
 assert(scumm_txn_clear(&journal));
 assert(journal.epoch==1 && journal.count==0 && journal.sequence==0);
 id.phase=SCUMM_TXN_REQUEST;
 assert(scumm_txn_begin(&batch,3,&id,changes,1));
 assert(scumm_txn_change(&batch,&change));assert(scumm_txn_commit(&journal,&batch));
 assert(journal.eligible[0]==0 && journal.eligible[1]==1);
 assert(scumm_txn_begin(&batch,0,&id,NULL,0));
 assert(scumm_txn_change(&batch,&change));assert(scumm_txn_commit(&journal,&batch));
 assert(journal.eligible[1]==1);
 id.phase=SCUMM_TXN_CLOCK;id.tick=1;id.size=0;
 assert(scumm_txn_begin(&batch,3,&id,changes,1));
 assert(scumm_txn_change(&batch,&change));
 assert(scumm_txn_commit(&journal,&batch));
 assert(journal.eligible[0]==0 && journal.eligible[1]==2);
 journal.sequence=UINT64_MAX;
 assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&id,changes,1));
 assert(scumm_txn_change(&batch,&change));
 assert(!scumm_txn_commit(&journal,&batch));
 assert(journal.exhausted && journal.sequence==UINT64_MAX && journal.eligible[1]==2);
 /* Observation exhaustion never prevents the caller's architectural commit. */
 unsigned architectural_value=0;
 architectural_value++;
 assert(!scumm_txn_commit(&journal,&batch));
 assert(architectural_value==1);
 journal.epoch=UINT64_MAX;
 assert(!scumm_txn_clear(&journal));
 assert(journal.eligible[1]==2);
 return 0;
}
