/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_color_events.h"
#include <assert.h>
#include <string.h>
static bool yes(const RoomColorRequest *q,void *p){(void)q;(void)p;return true;}
int main(void){char h[65];memset(h,'a',64);h[64]=0;ActorLogicState actors={.room_context_known=true,.current_room=2,.reset_epoch=1,.room_generation=3};RoomOwnedState start={0};RoomOwnedContext c;assert(room_owned_init(&c,1,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,h,&actors,&start,1));RoomColorRequest q={.a=4,.b=5,.selector=2};q.source=(RoomOwnedRequest){.epoch=1,.actor_epoch=1,.room_generation=3,.expected_room=2};memcpy(q.source.catalog_sha256,h,65);RoomColorPlan p;assert(room_color_plan(&c,&q,yes,NULL,&p)==ROOM_COLOR_OK);c.current=p.after;c.generation=1;
 ScummTxnIdentity id={0};ScummTxnBatch batch;ScummChange v[8];assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&id,v,8));assert(room_color_events(&batch,&c,&p));assert(batch.count==4);for(unsigned i=0;i<3;i++)assert(v[i].field==4&&v[i].subject==i);assert(v[3].field==5&&v[3].before==0&&v[3].after==1);
 size_t n=batch.count,t=batch.total;c.current.room_palette[0]++;assert(!room_color_events(&batch,&c,&p)&&batch.count==n&&batch.total==t);c.current=p.after;p.after.room_palette[2]++;assert(!room_color_events(&batch,&c,&p)&&batch.count==n);p.after=c.current;
 ScummTxnBatch small;ScummChange one[1];assert(scumm_txn_begin(&small,SCUMM_OBS_SCENE,&id,one,1));assert(room_color_events(&small,&c,&p)&&small.count==1&&small.total==4);ScummTxnBatch off;assert(scumm_txn_begin(&off,0,&id,NULL,0));assert(room_color_events(&off,&c,&p)&&!off.total);
 q.source.generation=c.generation;assert(room_color_plan(&c,&q,yes,NULL,&p)==ROOM_COLOR_OK);c.current=p.after;c.generation++;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&id,v,8));assert(room_color_events(&batch,&c,&p)&&batch.count==0);
 c.version=2;c.current=start;c.generation=0;q.source.generation=0;q.b=7;assert(room_color_plan(&c,&q,yes,NULL,&p)==ROOM_COLOR_OK);c.current=p.after;c.generation=1;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&id,v,8));assert(room_color_events(&batch,&c,&p)&&batch.count==2&&v[0].field==4&&v[0].subject==7&&v[1].field==5);
 return 0;}
