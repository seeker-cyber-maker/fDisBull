/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_room_source.h"
#include <string.h>

static uint16_t le16(const uint8_t *p)
{
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static void hex_sha(const uint8_t in[32], char out[65])
{
    static const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        out[2 * i] = digits[in[i] >> 4];
        out[2 * i + 1] = digits[in[i] & 15];
    }
    out[64] = '\0';
}

bool object_room_verify_obcd_span(const ObjectContextRowSpec *row,
    const FullResourceEntry *resource, void *opaque)
{
    const ObjectRoomSourceProfile *profile = opaque;
    if (!row || !resource || !profile || !profile->verify_bytes ||
        (profile->version != 1 && profile->version != 2) || profile->dialect != FULL_RESOURCE_CLASSIC ||
        profile->old_bundle != 1 || row->source.version != profile->version ||
        row->source.dialect != profile->dialect || row->source.old_bundle != profile->old_bundle ||
        profile->resource_kind != FULL_RESOURCE_ROOM ||
        profile->resource_id != row->source.resource_id ||
        profile->resource_id != resource->id ||
        profile->resource_view_id != row->source.view_id ||
        profile->resource_view_id != resource->identity.view_id ||
        profile->resource_generation != row->source.generation ||
        profile->resource_generation != resource->identity.generation ||
        memcmp(profile->resource_sha256, row->source.resource_sha256,
               OBJECT_CONTEXT_SHA256_HEX) ||
        row->source.reserved != 0 || profile->local_slot_count < 2 ||
        profile->local_slot_count > 256 || profile->local_slots_complete != 1 ||
        !profile->local_slot_occupied ||
        row->copy_kind > OBJECT_CONTEXT_INVENTORY ||
        row->source.resource_kind != FULL_RESOURCE_ROOM ||
        row->source.resource_id < 1 || row->source.resource_id > 255 ||
        resource->kind != FULL_RESOURCE_ROOM || resource->id != row->source.resource_id ||
        resource->backing != FULL_RESOURCE_BACKING_AVAILABLE ||
        resource->identity.view_id < (UINT64_C(1) << 29) ||
        !resource->bytes || resource->size < 28 || resource->size > UINT16_MAX ||
        row->source.view_id != resource->identity.view_id ||
        row->source.generation != resource->identity.generation)
        return false;

    char resource_sha[65];
    hex_sha(resource->identity.sha256, resource_sha);
    if (memcmp(row->source.resource_sha256, resource_sha, sizeof resource_sha) ||
        memcmp(profile->resource_sha256, resource_sha, sizeof resource_sha) ||
        !profile->verify_bytes(resource->bytes, resource->size, resource_sha,
                               profile->verify_opaque))
        return false;

    const uint8_t *bytes = resource->bytes;
    size_t size = resource->size;
    if (le16(bytes) != size) return false;

    /* room.c / v2 room_catalog layout: two independent object pointer arrays
     * start at byte 28; the OBCD array follows the OBIM array. */
    size_t object_count = bytes[20];
    size_t directory_end = 28u + 4u * object_count + bytes[22] + bytes[23];
    if (directory_end > size || object_count > profile->local_slot_count ||
        row->source.source_local_slot == 0 ||
        row->source.source_local_slot >= profile->local_slot_count ||
        (row->copy_kind == OBJECT_CONTEXT_LOCAL &&
         row->slot != row->source.source_local_slot))
        return false;

    /* resetRoomObjects/loadRoomObjects call findLocalObjectSlot once per
     * directory occurrence. It chooses the first empty local slot from 1;
     * object zero is reserved and never selected. resetRoomObject can leave
     * obj_nr zero, so that slot remains free and a later occurrence reuses it. */
    uint8_t occupied[256] = {0};
    for (size_t i = 0; i < profile->local_slot_count; ++i) {
        if (profile->local_slot_occupied[i] > 1) return false;
        occupied[i] = profile->local_slot_occupied[i];
    }
    size_t matching_directory_index = SIZE_MAX;
    for (size_t occurrence = 0; occurrence < object_count; ++occurrence) {
        size_t physical_slot = 1;
        while (physical_slot < profile->local_slot_count && occupied[physical_slot])
            ++physical_slot;
        if (physical_slot == profile->local_slot_count) return false;
        if (physical_slot == row->source.source_local_slot)
            matching_directory_index = occurrence;
        size_t occurrence_offset_word=28u+2u*object_count+2u*occurrence;
        if(occurrence_offset_word>size-2)return false;
        size_t occurrence_offset=le16(bytes+occurrence_offset_word);
        if(occurrence_offset<4||occurrence_offset>size-2)return false;
        size_t occurrence_extent=le16(bytes+occurrence_offset);
        if(occurrence_extent<14||occurrence_extent>size-occurrence_offset)return false;
        uint16_t occurrence_id=le16(bytes+occurrence_offset+4);
        if(occurrence_id)occupied[physical_slot]=1;
    }
    if (matching_directory_index == SIZE_MAX) return false;
    size_t offset_word = 28u + 2u * object_count +
                         2u * matching_directory_index;
    if (offset_word > size - 2) return false;
    size_t offset = le16(bytes + offset_word);
    if (offset < 4 || offset > size - 2) return false;
    size_t extent = le16(bytes + offset);
    if (extent < 14 || extent > size - offset || offset > UINT32_MAX ||
        extent > UINT32_MAX || row->source.offset != offset ||
        row->source.size != extent)
        return false;

    /* OBCD's object identity is the little-endian word at +4. Directory
     * duplicates and aliased spans are retained; slot identity is exact. */
    if (row->object_id < 1 || row->object_id > UINT16_MAX ||
        le16(bytes + offset + 4) != (uint16_t)row->object_id)
        return false;
    return profile->verify_bytes(bytes + offset, (uint32_t)extent,
                                 row->source.span_sha256,
                                 profile->verify_opaque);
}
