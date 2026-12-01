/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_costume.h"
/* ScummVM pin 38af1883 costume.cpp:1340-1410; actor.cpp:4361-4399. */
static bool hash_ok(const char h[65]) {
 if(h[64])return false;
 for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
 return true;
}
ActorV0CostumeResult actor_v0_costume_decode(const ActorV0CostumeRequest *q,
 const ActorV0CostumeState *before,const uint8_t *data,size_t size,ActorV0VerifyResource verify) {
 ActorV0CostumeResult r={.status=V0C_INVALID};if(!q||!before)return r;
 r.request=*q;r.before=*before;r.after=*before;
 if(q->source.kind!=3||!q->source.source_id||q->source.source_id>(1u<<29)-1||
    !hash_ok(q->source.code_sha256)||!hash_ok(q->source.catalog_sha256))return r;
 if(!q->costume_id){r.status=V0C_NOOP;return r;}
 /* actorV0Colors has 25 entries. Do not emulate out-of-range pointer use. */
 if(q->costume_id>=25){r.status=V0C_CAPACITY;return r;}
 if(!data||!size||!verify||!hash_ok(q->resource_sha256)){r.status=V0C_NEED_RESOURCE;return r;}
 if(!verify(data,size,q->resource_sha256)){r.status=V0C_HASH_MISMATCH;return r;}
 r.status=V0C_MALFORMED;
 if(size<9||size>UINT16_MAX||((size_t)data[0]|((size_t)data[1]<<8))!=size)return r;
 size_t frame_offset=9u+data[5]+((size_t)data[6]<<8),commands=9u+data[7]+((size_t)data[8]<<8);
 if(frame_offset>size||commands>size)return r;
 if(before->new_command==255||before->new_command==before->command){r.resource_used=true;r.status=V0C_NOOP;return r;}
 size_t at=commands+(size_t)before->new_command*8;
 if(at>size||size-at<8)return r;
 ActorV0CostumeState staged=*before;staged.command=before->new_command;
 for(unsigned i=0;i<8;i++) {
  uint8_t frame=data[at+i];if(frame==255)continue;
  bool flip=(frame&128)!=0;
  staged.channels.frame[i]=frame&127;
  if(staged.flipped[i]!=flip)staged.channels.start[i]=UINT16_MAX;
  staged.flipped[i]=flip;staged.repeat_new[i]=staged.anim_repeat;r.updated_limb_mask|=(uint8_t)(1u<<i);
 }
 r.after=staged;r.resource_used=true;r.status=V0C_CHANGED;return r;
}
