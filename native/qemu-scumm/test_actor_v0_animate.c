/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_v0_animate_events.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t raw[128];
static bool verify(const uint8_t *p,size_t n,const char *hash){return n==128&&hash[0]=='c'&&!memcmp(p,raw,n);}
int main(void){
 ActorLogicActor a[2]={{0}};a[1].generation=7;a[1].room=4;a[1].costume=5;a[1].facing=270;a[1].moving=8;a[1].anim_repeat=3;
 ActorLogicState s={.actors=a,.actor_count=2,.room_context_known=true,.current_room=4,.reset_epoch=3};ActorV0Extra extra[2]={{0}};
 ActorV0Context c={.count=2,.current=extra};ActorV0AnimateRequest q={.actor_id=1,.animation=0xfd,.repeat_byte=255,.reset_epoch=3,.actor_generation=7};
 q.source.kind=3;q.source.source_id=1;memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);
 raw[0]=128;raw[7]=16;for(unsigned i=0;i<8;i++)raw[25+4*8+i]=i|0x80;
 FullResourceEntry resource={.kind=FULL_RESOURCE_COSTUME,.id=5,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=raw,.size=128,.identity={.generation=5}};memset(resource.identity.sha256,0xcc,32);
 ActorV0AnimateResult r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);
 assert(r.status==V0A_READY&&r.actor.anim_repeat==-1&&r.actor.speaking==0&&!r.costume_called&&a[1].anim_repeat==3);
 q.animation=0xfe;r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);assert(r.status==V0A_READY&&r.actor.speaking==128);
 q.animation=4;q.repeat_byte=254;r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);
 assert(r.status==V0A_READY&&r.costume.resource_used&&r.actor.anim_repeat==-2&&r.extra.costume.command==4&&r.extra.costume.repeat_new[0]==-2&&r.actor.facing==270&&a[1].anim_repeat==3);
 ActorV0AnimateResult quiet=actor_v0_animate_stage(&s,&c,&q,&resource,verify,false);assert(quiet.status==V0A_READY&&quiet.delta_count==0&&quiet.extra.costume.command==r.extra.costume.command);
 q.animation=255;q.walk_script=256;r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);assert(r.status==V0A_NEED_WALK_SCRIPT&&a[1].moving==8);
 q.walk_script=0;r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);assert(r.status==V0A_READY&&r.actor.moving==2&&r.actor.anim_repeat==-1&&r.extra.costume.command==4);
 q.repeat_byte=0;ActorV0AnimateResult ordered=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);
 ScummChange events[128]={{0}};ScummTxnBatch batch={.changes=events,.capacity=128,.mask=2};char cat[65],asset[65];memset(cat,'b',64);cat[64]=0;memset(asset,'c',64);asset[64]=0;
 assert(actor_v0_animate_events(&batch,&ordered,cat,1u<<29,5,asset,true));
 assert(batch.count>5&&events[0].field==SCUMM_ACTOR_ANIM_REPEAT&&events[0].before_signed==3&&events[0].after_signed==0&&
        events[1].field==SCUMM_ACTOR_MOVING&&events[2].field==SCUMM_ACTOR_ANIM_REPEAT&&events[2].after_signed==-1&&
        events[3].field==43&&events[4].domain==SCUMM_CHANGE_RESOURCE&&events[5].field==42);
 size_t prior=batch.count;ordered.request.actor_id=2;assert(!actor_v0_animate_events(&batch,&ordered,cat,1u<<29,5,asset,true)&&batch.count==prior);
 resource.resident=0;r=actor_v0_animate_stage(&s,&c,&q,&resource,verify,true);assert(r.status==V0A_NEED_RESOURCE&&a[1].moving==8&&a[1].anim_repeat==3);resource.resident=1;
 a[1].room=3;q.animation=5;r=actor_v0_animate_stage(&s,&c,&q,NULL,NULL,true);assert(r.status==V0A_READY&&r.actor.facing==90&&!r.costume_called);
 q.animation=1;r=actor_v0_animate_stage(&s,&c,&q,NULL,NULL,true);assert(r.status==V0A_READY&&r.actor.facing==270&&!r.costume_called);
 puts("v0 animate stage tests passed");
}
