/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "audio_logic.h"
#include <string.h>
/* ScummVM 38af1883 script_v5.cpp:2625-2730, sound.cpp:205-224,970-996,
 * 1039-1059,1061-1112; sound.h:73-83; vars.cpp:110-158. */
static bool hash_ok(const char h[65]) {
 if(h[64])return false;
 for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
 return true;
}
static bool valid(const AudioLogicState *s,const AudioLogicRequest *q) {
 return s&&q&&s->version<=2&&s->dialect<=ACTOR_LOGIC_C64&&s->version==q->version&&s->dialect==q->dialect&&
   q->game_hooks_disabled&&q->source.kind==3&&q->source.source_id>0&&q->source.source_id<=(1u<<29)-1&&
   hash_ok(q->source.code_sha256)&&hash_ok(q->source.catalog_sha256)&&q->reset_epoch==s->reset_epoch&&
   q->state_generation==s->generation&&s->queue_pos<=10&&!s->external_uncertain;
}
static bool same_request(const AudioLogicRequest *a,const AudioLogicRequest *b) {
 return a->source.kind==b->source.kind&&a->source.source_id==b->source.source_id&&a->source.pc==b->source.pc&&
  a->source.slot==b->source.slot&&a->source.slot_generation==b->source.slot_generation&&
  !memcmp(a->source.code_sha256,b->source.code_sha256,65)&&!memcmp(a->source.catalog_sha256,b->source.catalog_sha256,65)&&
  a->reset_epoch==b->reset_epoch&&a->state_generation==b->state_generation&&a->operation_id==b->operation_id&&
  a->resource_generation==b->resource_generation&&a->version==b->version&&a->dialect==b->dialect&&
  a->op==b->op&&a->sound==b->sound&&a->game_hooks_disabled==b->game_hooks_disabled;
}
AudioLogicResult audio_logic_apply(AudioLogicState *s,const AudioLogicRequest *q,int32_t *vars,size_t count,
 AudioExecuteDevice device,void *opaque) {
 AudioLogicResult r={.status=AUDIO_INVALID};if(!q)return r;r.request=*q;
 if(!valid(s,q)||(unsigned)q->op>AUDIO_STOP_ALL||!q->operation_id||q->operation_id<=s->last_operation||
    s->generation==UINT64_MAX)return r;
 r.queue_before=r.queue_after=s->queue_pos;r.last_sound_before=r.last_sound_after=s->last_sound;
 AudioLogicState next=*s;
 if(q->op==AUDIO_START_SOUND||q->op==AUDIO_START_MUSIC) {
  if(s->queue_pos>=10){r.status=AUDIO_QUEUE_FULL;return r;}
  unsigned timer=17,last=37;
  if(s->version>0&&(!vars||count<=last))return r;
  uint32_t v=(uint32_t)q->sound&65535u;int16_t narrowed=(int16_t)(v<32768?(int32_t)v:(int32_t)v-65536);
  next.queue[next.queue_pos++]=(AudioQueueEntry){.sound=narrowed};next.last_sound=(uint32_t)q->sound;
  if(s->version>0){
   r.last_sound_var_written=true;r.last_sound_var_before=vars[last];
   if(q->op==AUDIO_START_SOUND){r.timer_written=true;r.timer_before=vars[timer];}
  }
 } else {
  r.device=(AudioDeviceCommand){.request=*q,.action=q->op==AUDIO_STOP_ALL?AUDIO_DEVICE_STOP_ALL:AUDIO_DEVICE_STOP_ID,
    .stop_cd=q->op==AUDIO_STOP_ALL?s->cd_sound!=0:(q->sound!=0&&q->sound==s->cd_sound),.cd_before=s->cd_sound};
  if(!device){r.status=AUDIO_PENDING_DRIVER;return r;}
  if(q->op==AUDIO_STOP_ALL){memset(next.queue,0,sizeof next.queue);next.queue_pos=0;next.last_sound=0;}
  else for(unsigned i=0;i<10;i++)if((int32_t)next.queue[i].sound==q->sound)memset(&next.queue[i],0,sizeof next.queue[i]);
  if(r.device.stop_cd){next.cd_sound=0;next.music_timer=0;next.replacement_start=0;}
  uint8_t before[203],after[203];
  if(!audio_logic_snapshot_encode(s,before,sizeof before))return r;
  AudioDeviceResult d=device(&r.device,opaque);
  if(!valid(s,q) || !audio_logic_snapshot_encode(s,after,sizeof after) || memcmp(before,after,sizeof before) ||
     (d!=AUDIO_DEVICE_APPLIED&&d!=AUDIO_DEVICE_NOT_APPLIED)) {
   s->external_uncertain=true;s->last_operation=q->operation_id;r.status=AUDIO_EXTERNAL_UNCERTAIN;return r;
  }
  if(d==AUDIO_DEVICE_NOT_APPLIED){r.status=AUDIO_PENDING_DRIVER;return r;}
 }
 next.generation++;next.last_operation=q->operation_id;
 if(r.timer_written)vars[17]=0;
 if(r.last_sound_var_written)vars[37]=q->sound;
 *s=next;r.queue_after=next.queue_pos;r.last_sound_after=next.last_sound;r.status=AUDIO_APPLIED;return r;
}
AudioLogicResult audio_logic_query(const AudioLogicState *s,const AudioLogicRequest *q,
 const AudioObservation *o,AudioVerifyObservation verify,bool count_known,uint32_t sound_count,
 AudioResourceLoaded resource,void *opaque) {
 AudioLogicResult r={.status=AUDIO_INVALID};if(!q)return r;r.request=*q;
 if(!valid(s,q)||q->op!=AUDIO_IS_RUNNING||!q->operation_id)return r;
 if(!q->sound){r.status=AUDIO_VALUE;r.value=0;return r;}
 if(!o||!verify||!same_request(q,&o->request)||!verify(o,opaque)){r.status=AUDIO_PENDING_OBSERVATION;return r;}
 if(q->sound==s->cd_sound){if(!o->cd_known){r.status=AUDIO_PENDING_OBSERVATION;return r;}
  r.status=AUDIO_VALUE;r.value=o->cd_running;return r;}
 if(!o->mixer_known){r.status=AUDIO_PENDING_OBSERVATION;return r;}
 if(o->mixer_active){r.status=AUDIO_VALUE;r.value=1;return r;}
 for(unsigned i=0;i<s->queue_pos;i++)if((int32_t)s->queue[i].sound==q->sound){r.status=AUDIO_VALUE;r.value=1;return r;}
 if(!o->midi_known){r.status=AUDIO_PENDING_OBSERVATION;return r;}
 if(o->midi_contains){r.status=AUDIO_VALUE;r.value=1;return r;}
 if(!count_known){r.status=AUDIO_PENDING_RESOURCE;return r;}
 if(q->sound>(int64_t)sound_count){r.status=AUDIO_VALUE;return r;}
 bool loaded=false;if(q->sound<0||!resource||!resource(q->sound,q->resource_generation,&loaded,opaque)){
  r.status=AUDIO_PENDING_RESOURCE;return r;
 }
 if(!loaded){r.status=AUDIO_VALUE;return r;}
 if(!o->music_engine_known){r.status=AUDIO_PENDING_OBSERVATION;return r;}
 if(!o->music_engine_present){r.status=AUDIO_VALUE;return r;}
 if(!o->music_known){r.status=AUDIO_PENDING_OBSERVATION;return r;}
 r.status=AUDIO_VALUE;r.value=o->music_status;return r;
}
bool audio_logic_reset(AudioLogicState *s,const AudioLogicState *initial,uint64_t epoch) {
 if(!s||!initial||initial->version!=s->version||initial->dialect!=s->dialect||
    initial->queue_pos>10||epoch<=s->reset_epoch||s->generation==UINT64_MAX)return false;
 uint64_t last=s->last_operation,generation=s->generation+1;AudioLogicState next=*initial;
 next.reset_epoch=epoch;next.generation=generation;next.last_operation=last;next.external_uncertain=s->external_uncertain;
 *s=next;return true;
}
size_t audio_logic_snapshot_size(void){return 203;}
static void le(uint8_t **p,uint64_t v,unsigned n){for(unsigned i=0;i<n;i++){*(*p)++=(uint8_t)v;v>>=8;}}
bool audio_logic_snapshot_encode(const AudioLogicState *s,uint8_t *out,size_t size) {
 if(!s||!out||size<audio_logic_snapshot_size()||s->version>2||s->dialect>ACTOR_LOGIC_C64||s->queue_pos>10)return false;
 uint8_t *p=out;le(&p,1,1);le(&p,s->version,1);le(&p,s->dialect,1);le(&p,s->queue_pos,1);le(&p,s->external_uncertain,1);
 le(&p,s->reset_epoch,8);le(&p,s->generation,8);le(&p,s->last_operation,8);le(&p,s->last_sound,4);
 le(&p,(uint16_t)s->cd_sound,2);le(&p,(uint32_t)s->music_timer,4);le(&p,s->replacement_start,4);
 for(unsigned i=0;i<10;i++){const AudioQueueEntry *x=&s->queue[i];le(&p,(uint16_t)x->sound,2);
  le(&p,(uint32_t)x->offset,4);le(&p,(uint16_t)x->channel,2);le(&p,(uint16_t)x->flags,2);
  le(&p,(uint16_t)x->freq,2);le(&p,(uint16_t)x->pan,2);le(&p,(uint16_t)x->volume,2);}
 return (size_t)(p-out)==audio_logic_snapshot_size();
}
