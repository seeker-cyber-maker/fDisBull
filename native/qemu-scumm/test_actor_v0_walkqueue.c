/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_v0_walkqueue.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
typedef struct Proof {const uint8_t *data;size_t size;} Proof;
static Proof proof;
static bool verify(const uint8_t *p,size_t n,const char *sha) {
 return n==proof.size&&sha[0]=='c'&&!memcmp(p,proof.data,n);
}
static size_t chain(uint8_t *room,unsigned boxes) {
 memset(room,0,512);room[21]=28;size_t p=28+5*boxes;room[p++]=255;
 for(unsigned i=0;i<boxes;i++){if(i+1<boxes)room[p++]=i+1;room[p++]=255;}
 room[0]=(uint8_t)p;room[1]=(uint8_t)(p>>8);return p;
}
int main(void) {
 uint8_t room[512],copy[512];size_t n=chain(room,4);memcpy(copy,room,n);proof=(Proof){copy,n};
 ActorV0WalkRequest q={.reset_epoch=1,.actor_generation=2,.room_generation=3,.resource_generation=4,
   .actor_id=1,.room=5,.current_box=0,.destination_box=3};
 q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=3;
 memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);memset(q.room_sha256,'c',64);
 ActorV0WalkQueue before={0};ActorV0WalkResult r=actor_v0_walkqueue(&q,&before,room,n,verify);
 assert(r.status==V0W_FOUND&&r.after.index==4&&r.after.new_box_entered);
 assert(r.after.queue[0]==0&&r.after.queue[1]==3&&r.after.queue[2]==2&&r.after.queue[3]==1);
 assert(r.after.history_count==4&&before.index==0);
 room[49]=255;memcpy(copy,room,n);r=actor_v0_walkqueue(&q,&before,room,n,verify);
 assert(r.status==V0W_NO_ROUTE_SOURCE_UNDERFLOW&&r.after.index==0);
 room[49]=1; /* a resource mutation without reverified identity is rejected */
 assert(actor_v0_walkqueue(&q,&before,room,n,verify).status==V0W_HASH_MISMATCH);
 /* Loader copies four terminated runs, the first is the optional prefix;
  * only three accessible adjacency lists remain after the engine skips it. */
 n=chain(room,4);memmove(room+50,room+49,n-49);room[49]=255;n++;room[0]=(uint8_t)n;memcpy(copy,room,n);proof.size=n;q.current_box=0;q.destination_box=2;
 r=actor_v0_walkqueue(&q,&before,room,n,verify);assert(r.status==V0W_FOUND&&r.after.queue[1]==2&&r.after.queue[2]==1);
 q.current_box=3;q.destination_box=0;assert(actor_v0_walkqueue(&q,&before,room,n,verify).status==V0W_MALFORMED);
 n=chain(room,17);memcpy(copy,room,n);proof.size=n;q.current_box=0;q.destination_box=16;
 r=actor_v0_walkqueue(&q,&before,room,n,verify);
 assert(r.status==V0W_FOUND&&r.after.index==16&&r.after.new_box_entered); /* source ignores final add failure */
 n=chain(room,18);memcpy(copy,room,n);proof.size=n;q.destination_box=17;
 assert(actor_v0_walkqueue(&q,&before,room,n,verify).status==V0W_CAPACITY);
 q.current_box=255;q.destination_box=1;
 r=actor_v0_walkqueue(&q,&before,room,n,verify);
 assert(r.status==V0W_FOUND&&r.after.index==2&&r.after.queue[0]==255&&r.after.queue[1]==1);
 puts("v0 walkqueue tests passed");
}
