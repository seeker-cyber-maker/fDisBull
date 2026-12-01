/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_color_ops.h"
#include <limits.h>
#include <string.h>
/* ScummVM pinned script_v2.cpp:1491-1524. No implicit palette upload or draw. */
RoomColorStatus room_color_plan(const RoomOwnedContext *c,const RoomColorRequest *q,RoomColorVerify verify,void *opaque,RoomColorPlan *out){
 if(!c||!q||!verify||!out||!c->actors||c->version<1||c->version>2||c->profile!=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK)return ROOM_COLOR_INVALID;
 if(q->source.epoch!=c->epoch||q->source.generation!=c->generation||memcmp(q->source.catalog_sha256,c->catalog_sha256,65)||!c->actors->room_context_known||q->source.actor_epoch!=c->actors->reset_epoch||q->source.room_generation!=c->actors->room_generation||q->source.expected_room!=c->actors->current_room||!verify(q,opaque))return ROOM_COLOR_STALE;
 if((q->selector&31u)==1)return ROOM_COLOR_SCROLL_DELEGATE;
 RoomColorPlan p={.request=*q,.before=c->current,.after=c->current};
 if((q->selector&31u)==2){
  if(c->version==2&&(q->b<0||q->b>255))return ROOM_COLOR_INDEX_REQUIRED;
  if(c->generation==UINT64_MAX)return ROOM_COLOR_CAPACITY;
  if(c->version==1){p.after.room_palette[0]=255;p.after.room_palette[1]=(uint8_t)q->a;p.after.room_palette[2]=(uint8_t)q->b;}
  else p.after.room_palette[(unsigned)q->b]=(uint8_t)q->a;
  p.after.full_redraw=1;
 }
 *out=p;return ROOM_COLOR_OK;
}
