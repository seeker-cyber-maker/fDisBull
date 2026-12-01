/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_snapshot_v2.h"
#include <string.h>
size_t actor_snapshot_v2_size(const FullActor *a) {
    if(!full_actor_snapshot_size(a))return 0;
    return 12+41*a->state.actor_count;
}
bool actor_snapshot_v2_encode(const FullActor *a,const uint16_t *costumes,size_t count,
                              uint8_t *out,size_t capacity) {
    size_t need=actor_snapshot_v2_size(a);
    if(!need || !costumes || !out || capacity<need || count!=a->state.actor_count)return false;
    for(size_t i=0;i<count;i++)if(costumes[i]!=a->state.actors[i].costume)return false;
    uint8_t v1[12+40*256];
    if(!full_actor_snapshot_encode(a,v1,sizeof(v1)))return false;
    memcpy(out,v1,12);out[0]=2;
    for(size_t i=0;i<count;i++) {
        const uint8_t *src=v1+12+i*40;uint8_t *dst=out+12+i*41;
        memcpy(dst,src,18);dst[18]=(uint8_t)(costumes[i]>>8);memcpy(dst+19,src+18,22);
    }
    return true;
}
