/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "transaction.h"
#include <string.h>

bool scumm_txn_begin(ScummTxnBatch *batch, unsigned mask,
                     const ScummTxnIdentity *identity,
                     ScummChange *storage, size_t capacity)
{
 memset(batch, 0, sizeof(*batch));
 batch->mask=mask & SCUMM_OBS_MASK;
 if(!batch->mask)return true;
 if(!identity || identity->size>SCUMM_CODE_MAX || identity->phase>SCUMM_TXN_INPUT || (capacity&&!storage))return false;
 batch->identity=*identity;
 if(batch->mask & SCUMM_OBS_SCENE){batch->changes=storage;batch->capacity=capacity;}
 return true;
}
bool scumm_txn_change(ScummTxnBatch *batch, const ScummChange *change)
{
 if(!(batch->mask & SCUMM_OBS_SCENE))return true;
 if(batch->total==SIZE_MAX)return false;
 ++batch->total;
 if(batch->count>=batch->capacity || !batch->changes)return false;
 batch->changes[batch->count++]=*change;
 return true;
}
static void append(ScummTxnJournal *journal, const ScummTxnBatch *batch,
                   unsigned channel, const ScummChange *change,
                   uint64_t scene_stored, uint32_t ordinal)
{
 ++journal->sequence;++journal->eligible[channel];
 if(journal->count>=journal->capacity || !journal->records){
  ++journal->dropped[channel];return;
 }
 ScummTxnRecord *record=&journal->records[journal->count++];
 memset(record,0,sizeof(*record));record->identity=batch->identity;record->transfer=batch->transfer;
 if(change)record->change=*change;
 record->sequence=journal->sequence;record->generation=journal->generation;
 record->channel=channel;record->selected_mask=batch->mask;
 record->scene_total=batch->total;record->scene_staged=batch->count;
 record->scene_stored=scene_stored;record->scene_ordinal=ordinal;
 record->scene_truncated=scene_stored<batch->total;
 ++journal->stored[channel];
}
bool scumm_txn_commit(ScummTxnJournal *journal, const ScummTxnBatch *batch)
{
 uint64_t disasm=((batch->mask & SCUMM_OBS_DISASM) && (batch->identity.phase==SCUMM_TXN_RETIRED || batch->identity.phase==SCUMM_TXN_COMPLETION))?1:0;
 uint64_t scene=(batch->mask & SCUMM_OBS_SCENE)?batch->total:0;
 if(journal->exhausted)return false;
 if(journal->count>journal->capacity || batch->count>batch->total){journal->exhausted=true;return false;}
 uint64_t free_slots=journal->records?journal->capacity-journal->count:0;
 uint64_t store_disasm=disasm&&free_slots?1:0;
 free_slots-=store_disasm;
 uint64_t staged_scene=scene?batch->count:0;
 uint64_t store_scene=staged_scene<free_slots?staged_scene:free_slots;
 uint64_t drop_disasm=disasm-store_disasm, drop_scene=scene-store_scene;
 if(scene>UINT64_MAX-disasm || journal->sequence>UINT64_MAX-scene-disasm ||
    journal->eligible[0]>UINT64_MAX-disasm || journal->eligible[1]>UINT64_MAX-scene ||
    journal->stored[0]>UINT64_MAX-store_disasm || journal->stored[1]>UINT64_MAX-store_scene ||
    journal->dropped[0]>UINT64_MAX-drop_disasm || journal->dropped[1]>UINT64_MAX-drop_scene){
  journal->exhausted=true;return false;
 }
 if(disasm)append(journal,batch,0,NULL,store_scene,0);
 if(batch->mask & SCUMM_OBS_SCENE){
  for(size_t index=0;index<batch->count;++index)append(journal,batch,1,&batch->changes[index],store_scene,(uint32_t)index);
  size_t lost=batch->total-batch->count;
  journal->sequence+=lost;journal->eligible[1]+=lost;journal->dropped[1]+=lost;
 }
 return true;
}
bool scumm_txn_clear(ScummTxnJournal *journal)
{
 if(journal->epoch==UINT64_MAX)return false;
 journal->count=0;journal->sequence=0;journal->exhausted=false;
 memset(journal->eligible,0,sizeof(journal->eligible));
 memset(journal->stored,0,sizeof(journal->stored));
 memset(journal->dropped,0,sizeof(journal->dropped));
 ++journal->epoch;return true;
}
