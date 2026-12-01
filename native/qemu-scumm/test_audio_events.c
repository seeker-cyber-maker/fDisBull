/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/audio_events.h"
#include <assert.h>
#include <string.h>
int main(void){
 const char *hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
 AudioLogicState a={.version=1,.reset_epoch=2,.generation=3},z=a;
 z.generation=4;z.last_operation=9;z.last_sound=300;z.queue_pos=1;z.queue[0].sound=300;
 AudioLogicResult r={.status=AUDIO_APPLIED,.request={.reset_epoch=2,.state_generation=3,.operation_id=9,.op=AUDIO_START_SOUND,.sound=300},.timer_written=true,.last_sound_var_written=true,.timer_before=7,.last_sound_var_before=8};
 ScummTxnIdentity id={.implicit_write_count=2,.implicit_writes={{17,7,0},{37,8,300}}};ScummChange changes[16];ScummTxnBatch b;
 assert(scumm_txn_begin(&b,SCUMM_OBS_SCENE,&id,changes,16));
 assert(audio_events_stage(&b,&a,&z,&r,hash));
 assert(b.identity.implicit_write_count==2&&b.identity.implicit_writes[0].index==17&&b.identity.implicit_writes[1].index==37);
 assert(b.count==5&&changes[0].field==13&&changes[1].field==14&&changes[2].field==2&&changes[3].field==3&&changes[4].field==1);
 assert(changes[3].value_kind==SCUMM_VALUE_SIGNED&&changes[3].after_signed==300);
 b.identity.implicit_writes[0].index=14;assert(!audio_events_stage(&b,&a,&z,&r,hash));
 assert(scumm_txn_begin(&b,SCUMM_OBS_SCENE,&id,changes,1));
 assert(audio_events_stage(&b,&a,&z,&r,hash)&&b.count==1&&b.total==5);
 assert(scumm_txn_begin(&b,SCUMM_OBS_DISASM,&id,0,0));
 assert(audio_events_stage(&b,&a,&z,&r,hash)&&b.count==0&&b.identity.implicit_write_count==2);
 return 0;
}
