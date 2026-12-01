/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_walkqueue.h"
#include <string.h>
/* ScummVM pin 38af1883 actor.cpp:306-413, room.cpp:793-850,
 * boxes.cpp:711-762. V0 adjacency source is a list per box, not v2 matrix. */
static bool hash_ok(const char h[65]) {
 if(h[64])return false;
 for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
 return true;
}
static bool visited(const ActorV0WalkQueue *q,uint8_t box) {
 for(unsigned i=0;i<q->history_count;i++)if(q->history[i]==box)return true;return false;
}
static bool add(ActorV0WalkQueue *q,uint8_t box) {
 if(q->index>=16||q->history_count==255)return false;
 q->queue[q->index++]=box;q->history[q->history_count++]=box;return true;
}
ActorV0WalkResult actor_v0_walkqueue(const ActorV0WalkRequest *q,const ActorV0WalkQueue *before,
 const uint8_t *room,size_t size,ActorV0VerifyRoom verify) {
 ActorV0WalkResult r={.status=V0W_INVALID};if(!q||!before)return r;
 r.request=*q;r.before=*before;r.after=*before;
 if(q->source.kind!=3||!q->source.source_id||q->source.source_id>(1u<<29)-1||
    !hash_ok(q->source.code_sha256)||!hash_ok(q->source.catalog_sha256)||!hash_ok(q->room_sha256)||
    before->index>16)return r;
 if(!room||!size||!verify){r.status=V0W_MISSING_RESOURCE;return r;}
 if(!verify(room,size,q->room_sha256)){r.status=V0W_HASH_MISMATCH;return r;}
 r.status=V0W_MALFORMED;
 if(size<28||size>UINT16_MAX||((size_t)room[0]|((size_t)room[1]<<8))!=size)return r;
 size_t at=room[21];if(at<28||at>=size)return r;unsigned count=0;
 while(at<size&&room[at]!=255) {
  if(count>=255||size-at<5)return r;
  count++;at+=5;
 }
 if(at>=size||(q->current_box!=255&&q->current_box>=count)||
    (q->destination_box!=255&&q->destination_box>=count))return r;
 /* room.cpp copies exactly count terminated runs, including a possible
  * leading sentinel. boxes.cpp then skips that sentinel before indexing. */
 at++;size_t matrix_end=at;
 for(unsigned i=0;i<count;i++){
  while(matrix_end<size&&room[matrix_end]!=255)matrix_end++;
  if(matrix_end>=size)return r;matrix_end++;
 }
 if(at<matrix_end&&room[at]==255)at++;
 size_t starts[255],ends[255];
 for(unsigned i=0;i<count;i++){
  starts[i]=ends[i]=SIZE_MAX;
  if(at>=matrix_end)continue;
  starts[i]=at;while(at<matrix_end&&room[at]!=255){if(room[at]>=count)return r;at++;}
  if(at>=matrix_end)return r;ends[i]=at++;
 }
 ActorV0WalkQueue staged=*before;memset(staged.queue,255,sizeof staged.queue);staged.index=0;staged.history_count=0;
 uint8_t box=q->current_box;
 if(box==q->destination_box){staged.new_box_entered=true;r.after=staged;r.status=V0W_FOUND;return r;}
 for(;;) {
  if(!add(&staged,box)){r.after=staged;r.status=V0W_CAPACITY;return r;}
  while(staged.index) {
   uint8_t next=255;
   if(box==255&&q->destination_box!=255)next=q->destination_box;
   else if(box!=255&&q->destination_box!=255) {
    if(starts[box]==SIZE_MAX)return r;
    for(size_t i=starts[box];i<ends[box];i++)if(room[i]==q->destination_box){next=q->destination_box;break;}
   }
   if(next==255&&staged.queue[staged.index-1]==255){r.after=staged;r.status=V0W_NO_ROUTE_SOURCE_UNDERFLOW;return r;}
   if(next==255&&starts[staged.queue[staged.index-1]]==SIZE_MAX)return r;
   if(next==255)for(size_t i=starts[staged.queue[staged.index-1]];i<ends[staged.queue[staged.index-1]];i++)
    if(!visited(&staged,room[i])){next=room[i];break;}
   if(next!=255) {
    if(next==q->destination_box) {
     staged.new_box_entered=true;(void)add(&staged,next);
     unsigned j=15;while(j>=1&&staged.queue[j]==255)j--;
     if(j>1)for(unsigned i=1;i<j;i++,j--){uint8_t tmp=staged.queue[i];staged.queue[i]=staged.queue[j];staged.queue[j]=tmp;}
     r.after=staged;r.status=V0W_FOUND;return r;
    }
    box=next;break;
   }
   staged.queue[--staged.index]=255;
   if(!staged.index){r.after=staged;r.status=V0W_NO_ROUTE_SOURCE_UNDERFLOW;return r;}
   box=staged.queue[staged.index-1];
  }
 }
}
