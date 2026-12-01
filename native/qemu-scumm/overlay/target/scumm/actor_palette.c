/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_palette.h"

/* ScummVM 38af1883 script_v2.cpp:710-737; actor.h:189,325-328. */
ActorPaletteResult actor_palette_set(ActorLogicState *s, unsigned version,
    int32_t id, int32_t index, int32_t color, uint16_t *tables, size_t values) {
    ActorPaletteResult r={.status=AP_BAD_ARGUMENT};
    if (!s || !s->actors || (version!=1 && version!=2)) return r;
    if (id<0 || (uint32_t)id>=s->actor_count || id>UINT16_MAX) {
        r.status=AP_BAD_ACTOR;return r;
    }
    if (version==1) index=id;
    if (index<0 || index>255) { r.status=AP_BAD_INDEX;return r; }
    if (!tables || s->actor_count>SIZE_MAX/256 || values!=s->actor_count*256) {
        r.status=AP_NEED_TABLE;return r;
    }
    ActorLogicActor *a=&s->actors[id];uint16_t *entry=&tables[(size_t)id*256+(unsigned)index];
    r.actor_id=(uint16_t)id;r.index=(uint16_t)index;r.before=*entry;
    r.after=(uint16_t)(uint32_t)color;r.redraw_before=a->need_redraw;r.redraw_after=true;
    r.status=(*entry!=r.after || !a->need_redraw) ? AP_CHANGED : AP_UNCHANGED;
    *entry=r.after;a->need_redraw=true;return r;
}
size_t actor_palette_snapshot_size(size_t count) {
    return count>UINT32_MAX || count>(SIZE_MAX-4)/512 ? 0 : 4+count*512;
}
bool actor_palette_snapshot_encode(const uint16_t *tables,size_t count,uint8_t *out,size_t size) {
    size_t need=actor_palette_snapshot_size(count);
    if (!need || !out || (count && !tables) || size<need) return false;
    uint32_t n=(uint32_t)count;
    for (unsigned i=0;i<4;i++) out[i]=(uint8_t)(n>>(8*i));
    for (size_t i=0;i<count*256;i++) {
        out[4+2*i]=(uint8_t)tables[i];out[5+2*i]=(uint8_t)(tables[i]>>8);
    }
    return true;
}
