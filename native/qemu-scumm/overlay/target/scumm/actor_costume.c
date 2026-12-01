/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_costume.h"
#include <string.h>
/* ScummVM 38af1883 actor.cpp:3639-3683, actor.h:54-88. */
ActorCostumeResult actor_costume_set(ActorLogicState *s,unsigned version,unsigned dialect,bool old_bundle,
    int32_t id,int32_t costume,ActorCostumeData *data,size_t count,uint16_t *pal,size_t n) {
    ActorCostumeResult r={.status=AC_BAD_ARGUMENT};
    if(!s||!s->actors||version>2||dialect!=0||!old_bundle)return r;
    if(id<0||(uint32_t)id>=s->actor_count||id>UINT16_MAX){r.status=AC_BAD_ACTOR;return r;}
    if(!data||count!=s->actor_count){r.status=AC_NEED_STATE;return r;}
    if(version==2 && (!pal||s->actor_count>SIZE_MAX/256||n!=s->actor_count*256)) {
        r.status=AC_NEED_PALETTE;return r;
    }
    ActorLogicActor *actor=&s->actors[id];
    if(actor->visible){r.status=AC_NEED_VISIBLE_ASSETS;return r;}
    ActorCostumeData *x=&data[id];r.actor_id=(uint16_t)id;r.before=actor->costume;
    r.after=(uint16_t)(uint32_t)costume;r.needs_init_before=x->needs_init;r.needs_init_after=true;
    x->needs_init=true;x->anim_counter=0;x->sound_counter=0;x->sound_pos=0;x->stopped=0;
    memset(x->anim_type,0,sizeof x->anim_type);
    for(unsigned i=0;i<16;i++)x->current[i]=x->start[i]=x->end[i]=x->frame[i]=UINT16_MAX;
    actor->costume=r.after;
    if(version==2){for(unsigned i=0;i<16;i++)pal[(size_t)id*256+i]=(uint16_t)i;r.reset_palette_count=16;}
    r.status=AC_CHANGED;return r;
}
size_t actor_costume_snapshot_size(size_t n) {
    return n>UINT32_MAX||n>(SIZE_MAX-4)/151?0:4+151*n;
}
static void le16(uint8_t **p,uint16_t v){*(*p)++=(uint8_t)v;*(*p)++=(uint8_t)(v>>8);}
bool actor_costume_snapshot_encode(const ActorCostumeData *d,size_t n,uint8_t *out,size_t size) {
    size_t need=actor_costume_snapshot_size(n);if(!need||!out||(n&&!d)||size<need)return false;
    uint8_t *p=out;for(unsigned i=0;i<4;i++)*p++=(uint8_t)((uint32_t)n>>(8*i));
    for(size_t i=0;i<n;i++) {
        *p++=d[i].needs_init;memcpy(p,d[i].anim_type,16);p+=16;le16(&p,d[i].anim_counter);
        *p++=d[i].sound_counter;*p++=d[i].sound_pos;le16(&p,d[i].stopped);
        for(unsigned j=0;j<16;j++)le16(&p,d[i].current[j]);
        for(unsigned j=0;j<16;j++)le16(&p,d[i].start[j]);
        for(unsigned j=0;j<16;j++)le16(&p,d[i].end[j]);
        for(unsigned j=0;j<16;j++)le16(&p,d[i].frame[j]);
    }
    return (size_t)(p-out)==need;
}
