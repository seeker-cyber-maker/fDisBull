/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_context.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t costume[128],room[128];static size_t room_size;
static bool verify(const uint8_t *data,size_t size,const char *hash) {
 return hash[0]=='c' && ((size==sizeof costume&&!memcmp(data,costume,size)) ||
                         (size==room_size&&!memcmp(data,room,size)));
}
int main(void) {
 costume[0]=128;costume[7]=16;for(unsigned i=0;i<8;i++)costume[41+i]=i;
 room[21]=28;size_t p=48;room[p++]=255;for(unsigned i=0;i<4;i++){if(i<3)room[p++]=i+1;room[p++]=255;}
 room_size=p;room[0]=p;
 ActorLogicActor a[2]={{0}};a[1].generation=7;a[1].costume=5;a[1].anim_repeat=-1;a[1].room=5;a[1].walkbox=0;a[1].walk_dest_box=3;
 ActorLogicState s={.actors=a,.actor_count=2,.reset_epoch=3,.room_context_known=true,.current_room=5,.room_generation=4};
 memset(s.room_sha256,'c',64);ActorV0Extra extra[2]={{0}};ActorV0Context ctx={.count=2,.current=extra};
 extra[1].costume.command=1;extra[1].costume.new_command=2;extra[1].costume.anim_repeat=-1;
 FullResourceEntry c={.kind=FULL_RESOURCE_COSTUME,.id=5,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,
  .bytes=costume,.size=sizeof costume,.identity={.view_id=1u<<29,.generation=5}};memset(c.identity.sha256,0xcc,32);
 ActorV0CostumeRequest cq={.reset_epoch=3,.actor_generation=7,.resource_generation=5,.actor_id=1,.costume_id=5};
 cq.source.kind=3;cq.source.source_id=1;memset(cq.source.code_sha256,'a',64);memset(cq.source.catalog_sha256,'b',64);memset(cq.resource_sha256,'c',64);
 ActorV0CostumeResult cr=actor_v0_costume_apply(&s,&ctx,&cq,&c,verify);
 assert(cr.status==V0C_CHANGED&&cr.resource_used&&extra[1].costume.command==2);
 cr=actor_v0_costume_apply(&s,&ctx,&cq,&c,verify);assert(cr.status==V0C_NOOP&&cr.resource_used);
 FullResourceEntry rr={.kind=FULL_RESOURCE_ROOM,.id=5,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,
  .bytes=room,.size=room_size,.identity={.view_id=(1u<<29)+1,.generation=6}};memset(rr.identity.sha256,0xcc,32);
 ActorV0WalkRequest w={.reset_epoch=3,.actor_generation=7,.room_generation=4,.resource_generation=6,
   .actor_id=1,.room=5,.current_box=0,.destination_box=3};w.source=cq.source;memset(w.room_sha256,'c',64);
 ActorV0WalkResult wr=actor_v0_walkqueue_apply(&s,&ctx,&w,&rr,verify);
 assert(wr.status==V0W_FOUND&&extra[1].walk.index==4&&extra[1].walk.queue[1]==3);
 ActorV0WalkQueue saved=extra[1].walk;w.destination_box=2;
 assert(actor_v0_walkqueue_apply(&s,&ctx,&w,&rr,verify).status==V0W_INVALID&&!memcmp(&saved,&extra[1].walk,sizeof saved));
 uint8_t out[890],out2[890];assert(actor_v0_context_snapshot_size(2)==sizeof out);
 assert(actor_v0_context_snapshot_encode(extra,2,out,sizeof out));
 extra[1].walk.history[254]=42;
 assert(actor_v0_context_snapshot_encode(extra,2,out2,sizeof out2)&&!memcmp(out,out2,sizeof out));
 extra[1].costume.anim_repeat=12;
 assert(actor_v0_context_snapshot_encode(extra,2,out2,sizeof out2)&&!memcmp(out,out2,sizeof out));
 puts("v0 context tests passed");
}
