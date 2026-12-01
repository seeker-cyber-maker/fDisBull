/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "audio_events.h"
#include <string.h>
static bool emit(ScummTxnBatch *b,const char *hash,unsigned field,unsigned subject,
                 bool sign,int64_t before,int64_t after)
{
 ScummChange c={0};
 if(before==after)return true;
 c.domain=SCUMM_CHANGE_AUDIO;c.field=field;c.subject=subject;
 c.value_kind=sign?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED;
 if(sign){c.before_signed=before;c.after_signed=after;}
 else{c.before=(uint64_t)before;c.after=(uint64_t)after;}
 memcpy(c.source_sha256,hash,65);
 if((b->mask & SCUMM_OBS_SCENE) && b->total==SIZE_MAX)return false;
 (void)scumm_txn_change(b,&c);return true;
}
bool audio_events_stage(ScummTxnBatch *b,const AudioLogicState *a,
                        const AudioLogicState *z,const AudioLogicResult *r,
                        const char hash[65])
{
 if(!b||!a||!z||!r||!hash||strlen(hash)!=64||r->status!=AUDIO_APPLIED||
    a->version!=z->version||a->reset_epoch!=z->reset_epoch||
    r->request.reset_epoch!=a->reset_epoch||r->request.state_generation!=a->generation||
    r->request.operation_id!=z->last_operation||a->generation==UINT64_MAX||
    z->generation!=a->generation+1||a->queue_pos>10||z->queue_pos>10||
    b->identity.implicit_write_count>2)return false;
 for(unsigned i=0;i<64;i++)if(!((hash[i]>='0'&&hash[i]<='9')||(hash[i]>='a'&&hash[i]<='f')))return false;
 if((r->timer_written||r->last_sound_var_written)&&(a->version<1||a->version>2))return false;
 ScummTxnWrite expected[2];unsigned n=0;
 if(r->timer_written)expected[n++]=(ScummTxnWrite){17,r->timer_before,0};
 if(r->last_sound_var_written)expected[n++]=(ScummTxnWrite){37,r->last_sound_var_before,r->request.sound};
 if(b->identity.implicit_write_count!=n)return false;
 for(unsigned i=0;i<n;i++)if(b->identity.implicit_writes[i].index!=expected[i].index||
   b->identity.implicit_writes[i].before!=expected[i].before||b->identity.implicit_writes[i].after!=expected[i].after)return false;
 bool ok=true;
 for(unsigned i=0;i<n;i++)ok=emit(b,hash,expected[i].index==17u?13:14,expected[i].index,true,expected[i].before,expected[i].after)&&ok;
 ok=emit(b,hash,10,0,true,a->cd_sound,z->cd_sound)&&ok;
 ok=emit(b,hash,11,0,true,a->music_timer,z->music_timer)&&ok;
 ok=emit(b,hash,12,0,false,a->replacement_start,z->replacement_start)&&ok;
 /* stopAll clears lastSound and queue position before the rows; start appends
  * the row before advancing queue_pos. Other operations leave these unchanged. */
 if(r->request.op==AUDIO_STOP_ALL){ok=emit(b,hash,2,0,false,a->last_sound,z->last_sound)&&ok;ok=emit(b,hash,1,0,false,a->queue_pos,z->queue_pos)&&ok;}
 else if(r->request.op==AUDIO_START_SOUND||r->request.op==AUDIO_START_MUSIC)ok=emit(b,hash,2,0,false,a->last_sound,z->last_sound)&&ok;
 for(unsigned i=0;i<10;i++){
  const AudioQueueEntry *x=&a->queue[i],*y=&z->queue[i];
  ok=emit(b,hash,3,i,true,x->sound,y->sound)&&ok;
  ok=emit(b,hash,4,i,true,x->offset,y->offset)&&ok;
  ok=emit(b,hash,5,i,true,x->channel,y->channel)&&ok;
  ok=emit(b,hash,6,i,true,x->flags,y->flags)&&ok;
  ok=emit(b,hash,7,i,true,x->freq,y->freq)&&ok;
  ok=emit(b,hash,8,i,true,x->pan,y->pan)&&ok;
  ok=emit(b,hash,9,i,true,x->volume,y->volume)&&ok;
 }
 if(r->request.op==AUDIO_START_SOUND||r->request.op==AUDIO_START_MUSIC)ok=emit(b,hash,1,0,false,a->queue_pos,z->queue_pos)&&ok;
 return ok;
}
