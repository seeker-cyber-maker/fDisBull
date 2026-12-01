/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_query.h"
#include <limits.h>

/* ScummVM pin 38af1883: script_v5.cpp:1251-1314, script_v2.cpp:
 * 1312-1364,1667-1671; object.cpp:1609-1653; util.cpp:38-45;
 * actor.h:277-279,309-317. */
ActorQueryResult actor_query(ActorLogicState *s, unsigned version, ActorQueryOp op,
                            int32_t id, int32_t operand, int32_t *elevation, size_t n) {
    ActorQueryResult r = { .status = AQ_BAD_ARGUMENT };
    if (!s || !s->actors || version > 2 || op > AQ_SET_ELEVATION || op < AQ_COSTUME)
        return r;
    /* v0 actorToObj asserts only the upper bound before typed bitwise OR;
     * a negative operand stays negative and getObjX/Y returns zero. */
    if ((op == AQ_X || op == AQ_Y) && version == 0 && id < 0) {
        r.status = AQ_VALUE; r.value = 0; return r;
    }
    if ((op == AQ_X || op == AQ_Y) && version != 0) {
        if (id < 1) { r.status = AQ_VALUE; r.value = 0; return r; }
        if ((uint32_t)id >= s->actor_count) {
            r.status = AQ_NEED_OBJECT; r.object_id = id; return r;
        }
    }
    if (id < 0 || (version == 0 && (op == AQ_X || op == AQ_Y) && id > 255) ||
        (uint32_t)id >= s->actor_count) {
        r.status = op == AQ_ROOM ? AQ_VALUE : AQ_BAD_ACTOR; return r;
    }
    ActorLogicActor *a = &s->actors[id];
    r.status = AQ_VALUE;
    switch (op) {
    case AQ_COSTUME: r.value = a->costume; break;
    case AQ_FACING:
        r.value = a->facing >= 71 && a->facing <= 109 ? 1 :
                  a->facing >= 109 && a->facing <= 251 ? 2 :
                  a->facing >= 251 && a->facing <= 289 ? 0 : 3; break;
    case AQ_MOVING: r.value = a->moving; break;
    case AQ_ROOM: r.value = a->room; break;
    case AQ_X: r.value = a->x; break;
    case AQ_Y: r.value = a->y; break;
    case AQ_WALKBOX:
        if (!s->room_context_known) { r.status = AQ_NEED_CONTEXT; return r; }
        r.value = a->room == s->current_room ? a->walkbox : 255; break;
    case AQ_ELEVATION:
    case AQ_SET_ELEVATION:
        if (!elevation || n != s->actor_count) { r.status = AQ_NEED_CONTEXT; return r; }
        r.before = elevation[id]; r.value = r.before;
        r.redraw_before = r.redraw_after = a->need_redraw;
        if (op == AQ_SET_ELEVATION) {
            if (version == 0) { r.status = AQ_BAD_ARGUMENT; return r; }
            uint32_t b = (uint32_t)operand & 255u;
            int16_t next = (int16_t)(b < 128 ? (int32_t)b : (int32_t)b - 256);
            r.value = next;
            if (next != elevation[id]) {
                elevation[id] = next; a->need_redraw = true;
                r.redraw_after = true; r.status = AQ_CHANGED;
            } else r.status = AQ_UNCHANGED;
        }
        break;
    }
    return r;
}
size_t actor_elevation_snapshot_size(size_t count) {
    return count > UINT32_MAX || count > (SIZE_MAX-4)/4 ? 0 : 4 + count*4;
}
bool actor_elevation_snapshot_encode(const int32_t *v, size_t count, uint8_t *out, size_t size) {
    size_t need = actor_elevation_snapshot_size(count);
    if (!need || !out || (count && !v) || size < need) return false;
    uint32_t n = (uint32_t)count;
    for (unsigned i=0;i<4;i++) out[i]=(uint8_t)(n>>(8*i));
    for (size_t i=0;i<count;i++) {
        uint32_t x=(uint32_t)v[i];
        for (unsigned j=0;j<4;j++) out[4+4*i+j]=(uint8_t)(x>>(8*j));
    }
    return true;
}
