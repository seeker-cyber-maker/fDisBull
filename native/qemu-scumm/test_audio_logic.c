/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/audio_logic.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static AudioDeviceResult device(const AudioDeviceCommand *command,void *opaque) {
 AudioDeviceResult *result=opaque;assert(command->request.operation_id>0);return *result;
}
static bool observation(const AudioObservation *o,void *opaque) {
 (void)opaque;return o->observation_generation==44;
}
static bool resource(int32_t sound,uint64_t generation,bool *loaded,void *opaque) {
 (void)opaque;if(sound!=2||generation!=11)return false;*loaded=true;return true;
}
int main(void) {
 AudioLogicState s={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=3,.generation=1};
 AudioLogicState initial=s;int32_t vars[64]={0};vars[17]=99;
 AudioLogicRequest q={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=3,.state_generation=1,
   .operation_id=1,.resource_generation=11,.op=AUDIO_START_SOUND,.sound=65535,.game_hooks_disabled=true};
 q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=4;
 memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);
 AudioLogicResult r=audio_logic_apply(&s,&q,vars,64,NULL,NULL);
 assert(r.status==AUDIO_APPLIED && s.queue_pos==1 && s.queue[0].sound==-1 && s.last_sound==65535 && vars[37]==65535 && vars[17]==0);
 vars[17]=55;q.op=AUDIO_START_MUSIC;q.sound=5;q.operation_id=2;q.state_generation=s.generation;
 assert(audio_logic_apply(&s,&q,vars,64,NULL,NULL).status==AUDIO_APPLIED && s.queue[1].sound==5 && vars[17]==55);
 q.op=AUDIO_IS_RUNNING;q.sound=0;q.operation_id=3;q.state_generation=s.generation;
 assert(audio_logic_query(&s,&q,NULL,NULL,false,0,NULL,NULL).status==AUDIO_VALUE);
 q.sound=5;AudioObservation o={.request=q,.observation_generation=44,.mixer_known=true};
 r=audio_logic_query(&s,&q,&o,observation,true,20,resource,NULL);assert(r.status==AUDIO_VALUE&&r.value==1);
 o.request.source.slot_generation++;assert(audio_logic_query(&s,&q,&o,observation,true,20,resource,NULL).status==AUDIO_PENDING_OBSERVATION);
 o.request=q;q.sound=8;o.request=q;o.midi_known=true;o.midi_contains=true;
 assert(audio_logic_query(&s,&q,&o,observation,true,20,resource,NULL).value==1);
 q.sound=9;o.request=q;o.midi_contains=false;
 r=audio_logic_query(&s,&q,&o,observation,true,3,resource,NULL);assert(r.status==AUDIO_VALUE&&r.value==0);
 q.sound=2;o.request=q;o.music_engine_known=true;o.music_engine_present=true;o.music_known=true;o.music_status=7;
 r=audio_logic_query(&s,&q,&o,observation,true,20,resource,NULL);assert(r.status==AUDIO_VALUE&&r.value==7);
 s.cd_sound=2;o.cd_known=true;o.cd_running=false;
 r=audio_logic_query(&s,&q,&o,observation,true,20,resource,NULL);assert(r.status==AUDIO_VALUE&&r.value==0);
 q.op=AUDIO_STOP_SOUND;q.sound=5;q.operation_id=4;q.state_generation=s.generation;
 AudioLogicState before=s;assert(audio_logic_apply(&s,&q,vars,64,NULL,NULL).status==AUDIO_PENDING_DRIVER);
 assert(!memcmp(&s,&before,sizeof s));AudioDeviceResult dr=AUDIO_DEVICE_NOT_APPLIED;
 assert(audio_logic_apply(&s,&q,vars,64,device,&dr).status==AUDIO_PENDING_DRIVER&&!memcmp(&s,&before,sizeof s));
 dr=AUDIO_DEVICE_APPLIED;
 assert(audio_logic_apply(&s,&q,vars,64,device,&dr).status==AUDIO_APPLIED);
 assert(s.queue_pos==2&&s.queue[1].sound==0&&s.last_sound==5);
 q.sound=65535;q.operation_id=5;q.state_generation=s.generation;
 assert(audio_logic_apply(&s,&q,vars,64,device,&dr).status==AUDIO_APPLIED&&s.queue[0].sound==-1);
 q.op=AUDIO_STOP_ALL;q.operation_id=6;q.state_generation=s.generation;s.music_timer=8;s.replacement_start=9;
 assert(audio_logic_apply(&s,&q,vars,64,device,&dr).status==AUDIO_APPLIED);
 assert(!s.queue_pos&&!s.last_sound&&!s.cd_sound&&!s.music_timer&&!s.replacement_start);
 q.op=AUDIO_START_SOUND;q.operation_id=7;q.state_generation=s.generation;
 s.queue_pos=10;before=s;assert(audio_logic_apply(&s,&q,vars,64,NULL,NULL).status==AUDIO_QUEUE_FULL);
 assert(!memcmp(&s,&before,sizeof s));s.queue_pos=0;
 q.op=AUDIO_STOP_SOUND;q.operation_id=8;q.state_generation=s.generation;dr=AUDIO_DEVICE_PARTIAL_UNKNOWN;
 assert(audio_logic_apply(&s,&q,vars,64,device,&dr).status==AUDIO_EXTERNAL_UNCERTAIN&&s.external_uncertain);
 assert(audio_logic_reset(&s,&initial,4)&&s.external_uncertain&&s.last_operation==8&&s.reset_epoch==4);
 assert(audio_logic_apply(&s,&q,vars,64,NULL,NULL).status==AUDIO_INVALID);
 uint8_t bytes[203];assert(audio_logic_snapshot_size()==sizeof bytes&&audio_logic_snapshot_encode(&s,bytes,sizeof bytes));
 AudioLogicState v0={.version=0,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=1,.generation=1};
 q.version=0;q.reset_epoch=1;q.state_generation=1;q.operation_id=1;q.op=AUDIO_START_SOUND;q.sound=3;
 vars[17]=88;vars[37]=99;
 r=audio_logic_apply(&v0,&q,vars,64,NULL,NULL);
 assert(r.status==AUDIO_APPLIED&&!r.timer_written&&!r.last_sound_var_written&&vars[17]==88&&vars[37]==99&&v0.queue[0].sound==3);
 AudioLogicState v1={.version=1,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=1,.generation=1};
 q.version=1;q.sound=4;vars[14]=77;vars[23]=66;
 r=audio_logic_apply(&v1,&q,vars,37,NULL,NULL);
 assert(r.status==AUDIO_INVALID&&vars[14]==77&&vars[23]==66&&vars[17]==88&&vars[37]==99);
 r=audio_logic_apply(&v1,&q,vars,38,NULL,NULL);
 assert(r.status==AUDIO_APPLIED&&vars[14]==77&&vars[23]==66&&vars[17]==0&&vars[37]==4);
 q.op=AUDIO_START_MUSIC;q.operation_id=2;q.state_generation=v1.generation;q.sound=8;vars[17]=55;
 r=audio_logic_apply(&v1,&q,vars,38,NULL,NULL);
 assert(r.status==AUDIO_APPLIED&&vars[14]==77&&vars[23]==66&&vars[17]==55&&vars[37]==8);
 puts("audio logic tests passed");
}
