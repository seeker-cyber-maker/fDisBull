/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_color_events.h"
#include <string.h>
static bool bound(const RoomColorRequest *q,void *opaque){(void)q;(void)opaque;return true;}
static void emit(ScummTxnBatch *b,unsigned field,unsigned subject,unsigned before,unsigned after,const char hash[65]){
 if(before==after)return;ScummChange v={.domain=SCUMM_CHANGE_ROOM,.field=field,.subject=subject,.before=before,.after=after};memcpy(v.source_sha256,hash,65);(void)scumm_txn_change(b,&v);
}
bool room_color_events(ScummTxnBatch *b,const RoomOwnedContext *c,const RoomColorPlan *p){
 if(!b||!c||!p||!c->actors||(p->request.selector&31u)!=2||p->request.source.generation==UINT64_MAX||c->epoch!=p->request.source.epoch||c->generation!=p->request.source.generation+1)return false;
 RoomOwnedContext prior=*c;prior.current=p->before;prior.generation=p->request.source.generation;RoomColorPlan rebuilt;
 if(room_color_plan(&prior,&p->request,bound,NULL,&rebuilt)!=ROOM_COLOR_OK)return false;
 uint8_t actual[ROOM_OWNED_SNAPSHOT_SIZE],expected[ROOM_OWNED_SNAPSHOT_SIZE],planned[ROOM_OWNED_SNAPSHOT_SIZE];RoomOwnedContext test=*c;test.current=rebuilt.after;
 if(!room_owned_snapshot_encode(c,actual,sizeof actual)||!room_owned_snapshot_encode(&test,expected,sizeof expected))return false;
 test.current=p->after;if(!room_owned_snapshot_encode(&test,planned,sizeof planned)||memcmp(actual,expected,sizeof actual)||memcmp(planned,expected,sizeof planned)||b->total>SIZE_MAX-4)return false;
 if(c->version==1)for(unsigned i=0;i<3;i++)emit(b,4,i,p->before.room_palette[i],rebuilt.after.room_palette[i],c->catalog_sha256);
 else {unsigned i=(unsigned)p->request.b;emit(b,4,i,p->before.room_palette[i],rebuilt.after.room_palette[i],c->catalog_sha256);}
 emit(b,5,0,p->before.full_redraw,rebuilt.after.full_redraw,c->catalog_sha256);return true;
}
