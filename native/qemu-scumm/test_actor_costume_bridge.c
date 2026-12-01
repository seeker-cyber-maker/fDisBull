/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_costume_bridge.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t raw[128];
static bool verify(const uint8_t *p,size_t n,const char *sha) {
 return n==sizeof raw&&sha[0]=='c'&&!memcmp(p,raw,n);
}
static bool reject_hash(const uint8_t *p,size_t n,const char *sha) {(void)p;(void)n;(void)sha;return false;}
int main(void) {
 ActorLogicActor actor[2]={{0}};ActorLogicState s={.actors=actor,.actor_count=2,.reset_epoch=7,
     .room_context_known=true,.current_room=2};ActorCostumeLive rows[2]={{0}};
 ActorCostumeContext ctx={.count=2,.current=rows,.old_bundle_no_new_costumes=true};
 actor[1].generation=9;actor[1].costume=5;actor[1].facing=270;actor[1].room=2;
 for(unsigned i=0;i<16;i++)rows[1].data.frame[i]=65535;
 rows[1].anim_progress=8;rows[1].data.anim_counter=6;rows[1].frame_byte=7;
 raw[0]=128;raw[4]=3;raw[5]=0x58;raw[7]=60;raw[41]=70;raw[62]=0x11;
 raw[70]=0;raw[71]=0x80;raw[72]=2;raw[73]=0x82;
 FullResourceEntry resource={.kind=FULL_RESOURCE_COSTUME,.id=5,.backing=FULL_RESOURCE_BACKING_AVAILABLE,
  .resident=1,.bytes=raw,.size=sizeof raw,.identity={.view_id=1u<<29,.generation=4}};
 memset(resource.identity.sha256,0xcc,32);
 ActorCostumeDecodeRequest q={.reset_epoch=7,.actor_generation=9,.resource_generation=4,.actor_id=1,
   .costume_id=5,.facing=270,.usemask=0xffff,.version=2,.old_bundle_no_new_costumes=true};
 q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=3;
 memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);memset(q.resource_sha256,'c',64);
 ActorCostumeLive before=rows[1];resource.resident=0;
 assert(actor_costume_start(&s,&ctx,&q,&resource,verify,true,false).status==ACB_NEED_RESIDENCY);
 assert(!memcmp(&before,&rows[1],sizeof before)&&!actor[1].need_redraw);resource.resident=1;
 q.resource_generation=5;assert(actor_costume_start(&s,&ctx,&q,&resource,verify,true,false).status==ACB_INVALID);
 assert(!memcmp(&before,&rows[1],sizeof before));q.resource_generation=4;
 assert(actor_costume_start(&s,&ctx,&q,&resource,reject_hash,true,false).status==ACB_BAD_RESOURCE);
 assert(!memcmp(&before,&rows[1],sizeof before)&&!actor[1].need_redraw);
 ActorLogicActor muted_actors[2];memcpy(muted_actors,actor,sizeof actor);ActorCostumeLive muted_rows[2];memcpy(muted_rows,rows,sizeof rows);
 ActorLogicState muted=s;muted.actors=muted_actors;ActorCostumeContext muted_ctx=ctx;muted_ctx.current=muted_rows;
 ActorCostumeBridgeResult r=actor_costume_start(&s,&ctx,&q,&resource,verify,true,false);
 assert(r.status==ACB_CHANGED && r.resource_used && r.trace_count==1 && !r.ordered_history_unavailable && rows[1].anim_progress==0 && rows[1].data.anim_counter==0 &&
        rows[1].frame_byte==0 && rows[1].data.current[0]==0x8002 && rows[1].data.end[0]==4 && actor[1].need_redraw);
 ActorCostumeBridgeResult silent=actor_costume_start(&muted,&muted_ctx,&q,&resource,verify,false,false);
 assert(silent.status==ACB_CHANGED && silent.resource_used && silent.trace_count==0 && !silent.ordered_history_unavailable &&
        !memcmp(&muted_actors[1],&actor[1],sizeof actor[1]) && !memcmp(&muted_rows[1],&rows[1],sizeof rows[1]));
 /* Two different active frame groups require repeated full-mask decoding:
  * anim1 rewrites limb0; anim5 then clears the stop bit on limb1. */
 rows[1].data.frame[1]=4;rows[1].data.stopped=2;raw[4]=7;
 raw[43]=80;raw[51]=90;raw[63]=0x7a;
 raw[80]=0;raw[81]=0x80;raw[82]=2;raw[83]=0;
 raw[90]=0;raw[91]=0x40;raw[92]=3;raw[93]=0;
 q.facing=90;resource.resident=0;before=rows[1];
 assert(actor_costume_direction(&s,&ctx,&q,&resource,verify,true).status==ACB_NEED_RESIDENCY);
 assert(actor[1].facing==270 && !memcmp(&before,&rows[1],sizeof before));resource.resident=1;
 raw[51]=127;
 assert(actor_costume_direction(&s,&ctx,&q,&resource,verify,true).status==ACB_BAD_RESOURCE);
 assert(actor[1].facing==270 && !memcmp(&before,&rows[1],sizeof before));raw[51]=90;
 memcpy(muted_actors,actor,sizeof actor);memcpy(muted_rows,rows,sizeof rows);muted=s;muted.actors=muted_actors;
 muted_ctx=ctx;muted_ctx.current=muted_rows;
 r=actor_costume_direction(&s,&ctx,&q,&resource,verify,true);
 assert(r.status==ACB_CHANGED && r.resource_used && r.trace_count==2 && r.ordered_history_unavailable &&
        r.trace[0].frame==0 && r.trace[1].frame==1 && r.trace[0].after.data.frame[0]==1 &&
        r.trace[1].before.data.frame[0]==1 && r.trace[1].after.frame_byte==1 &&
        actor[1].facing==90 && !(rows[1].data.stopped&2) &&
        rows[1].data.frame[0]==1 && rows[1].frame_byte==1);
 silent=actor_costume_direction(&muted,&muted_ctx,&q,&resource,verify,false);
 assert(silent.status==ACB_CHANGED && silent.resource_used && !silent.trace_count && !silent.ordered_history_unavailable &&
        !memcmp(&muted_actors[1],&actor[1],sizeof actor[1]) && !memcmp(&muted_rows[1],&rows[1],sizeof rows[1]));
 assert(actor_costume_direction(&s,&ctx,&q,&resource,verify,true).status==ACB_UNCHANGED);
 actor[1].facing=270;q.facing=270;
 q.frame=56;before=rows[1];
 assert(actor_costume_start(&s,&ctx,&q,&resource,verify,true,false).status==ACB_NEED_FRAME);
 assert(!memcmp(&before,&rows[1],sizeof before));
 r=actor_costume_start(&s,&ctx,&q,&resource,verify,true,true);
 assert(r.status==ACB_CHANGED&&rows[1].frame_byte==56);
 q.frame=62;before=rows[1];
 assert(actor_costume_start(&s,&ctx,&q,&resource,verify,true,true).status==ACB_INVALID);
 assert(!memcmp(&before,&rows[1],sizeof before));
 rows[1].anim_progress=5;rows[1].data.anim_counter=8;actor[1].need_redraw=false;q.frame=65536;
 r=actor_costume_start(&s,&ctx,&q,&resource,verify,true,false);
 assert(r.status==ACB_CHANGED && rows[1].anim_progress==0 && rows[1].data.anim_counter==0 &&
        rows[1].frame_byte==0 && actor[1].need_redraw);
 uint16_t palette[512]={0};actor[1].visible=true;before=rows[1];
 assert(actor_costume_assign(&s,&ctx,2,1,256,7,9,palette,512).status==ACB_NEED_VISIBLE);
 assert(actor[1].costume==5 && !memcmp(&before,&rows[1],sizeof before));
 actor[1].visible=false;r=actor_costume_assign(&s,&ctx,2,1,256,7,9,palette,512);
 assert(r.status==ACB_CHANGED && actor[1].costume==256 && rows[1].data.needs_init && palette[256+15]==15);
 puts("actor costume bridge tests passed");
}
