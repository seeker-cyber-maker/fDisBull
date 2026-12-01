/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_ROOM_SOURCE_H
#define FDB_SCUMM_OBJECT_ROOM_SOURCE_H
#include "object_context.h"

typedef struct ObjectRoomSourceProfile {
    uint8_t version, dialect, old_bundle;
    uint32_t resource_kind;
    int32_t resource_id;
    uint64_t resource_view_id, resource_generation;
    char resource_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint16_t local_slot_count;
    uint8_t local_slots_complete;
    const uint8_t *local_slot_occupied; /* complete pre-load _objs[] occupancy bitmap */
    FullResourceVerifyBytes verify_bytes;
    void *verify_opaque;
} ObjectRoomSourceProfile;

/* Drop-in ObjectContextVerifyOBCDSpan callback for the parsed old-bundle
 * v2/classic room format. `source_local_slot` is the physical `_objs[]` slot
 * assigned by findLocalObjectSlot(), not a room-directory index. The supplied
 * complete pre-load occupancy bitmap is replayed in source directory order;
 * slot zero is reserved. The complete room and exact OBCD extent are both
 * reverified by the supplied SHA-256 verifier. Other profiles remain pending. */
bool object_room_verify_obcd_span(const ObjectContextRowSpec *row,
    const FullResourceEntry *resource, void *opaque);

#endif
