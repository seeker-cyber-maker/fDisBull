/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_v0_costume.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t raw[128];
static bool verify(const uint8_t *p,size_t size,const char *sha) {
 return size==sizeof raw&&sha[0]=='c'&&!memcmp(p,raw,size);
}
int main(void) {
 ActorV0CostumeRequest q={.reset_epoch=1,.actor_generation=2,.resource_generation=3,.actor_id=1,.costume_id=5};
 q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=4;
 memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);memset(q.resource_sha256,'c',64);
 ActorV0CostumeState before={.command=1,.new_command=2,.anim_repeat=-1};
 for(unsigned i=0;i<8;i++){before.channels.start[i]=7;before.repeat_new[i]=5;}
 raw[0]=128;raw[7]=16;const uint8_t limbs[]={0x81,0xff,2,0x83,4,5,6,7};memcpy(raw+41,limbs,8);
 ActorV0CostumeResult r=actor_v0_costume_decode(&q,&before,raw,sizeof raw,verify);
 assert(r.status==V0C_CHANGED && r.resource_used && r.after.command==2 && r.updated_limb_mask==0xfd);
 assert(r.after.channels.frame[0]==1&&r.after.flipped[0]&&r.after.channels.start[0]==65535&&r.after.repeat_new[0]==-1);
 assert(r.after.channels.frame[2]==2&&!r.after.flipped[2]&&r.after.channels.start[2]==7&&r.after.repeat_new[2]==-1);
 assert(r.after.repeat_new[1]==5&&before.command==1);
 before.command=2;r=actor_v0_costume_decode(&q,&before,raw,sizeof raw,verify);
 assert(r.status==V0C_NOOP&&r.resource_used);
 q.costume_id=0;r=actor_v0_costume_decode(&q,&before,NULL,0,NULL);assert(r.status==V0C_NOOP&&!r.resource_used);
 q.costume_id=25;assert(actor_v0_costume_decode(&q,&before,raw,sizeof raw,verify).status==V0C_CAPACITY);
 q.costume_id=5;before.command=1;raw[7]=255;raw[8]=255;
 r=actor_v0_costume_decode(&q,&before,raw,sizeof raw,verify);
 assert(r.status==V0C_MALFORMED&&r.after.command==before.command);
 puts("v0 costume decode tests passed");
}
