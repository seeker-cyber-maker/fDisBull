/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_OBJECT_INVENTORY_LOGIC_H
#define FDISBULL_SCUMM_OBJECT_INVENTORY_LOGIC_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum OIStatus { OI_OK, OI_UNCHANGED, OI_MISSING, OI_NEEDS_CONTEXT, OI_INVALID, OI_CAPACITY } OIStatus;
typedef enum OIKind { OI_FOREGROUND, OI_BACKGROUND, OI_ACTOR } OIKind;
typedef enum OILocation { OI_NOT_FOUND, OI_ROOM, OI_FLOATING, OI_INVENTORY } OILocation;
typedef enum OIOperation { OI_GET_OWNER, OI_SET_OWNER, OI_GET_LOCATION, OI_GET_PREPOSITION, OI_SET_PREPOSITION, OI_CLASS_TEST, OI_PICKUP, OI_SET_INTRINSIC_ON, OI_SET_INTRINSIC_OFF } OIOperation;
enum { OI_NEED_OBJECT_TABLE=1u<<0, OI_NEED_LOCAL_TABLE=1u<<1, OI_NEED_INVENTORY=1u<<2, OI_NEED_OBCD=1u<<3, OI_NEED_EGO=1u<<4, OI_NEED_GAME_HOOK=1u<<5, OI_NEED_COMMAND_OBJECT=1u<<6, OI_NEED_ROOM_CONTEXT=1u<<7, OI_NEED_UI_CONTEXT=1u<<8, OI_NEED_UI_HOOK=1u<<9, OI_NEED_EXECUTION_SCOPE=1u<<10 };
typedef struct OIObject {
    int32_t id;                 /* plain ID for v1/v2; low byte for v0 */
    uint16_t local_slot;        /* zero is the reserved empty slot */
    OIKind kind;                /* v0's typed identity; v1/v2 must be foreground */
    bool local_present, floating, inventory_copy, obcd_known;
    uint8_t class_bits, preposition_byte;
    uint16_t inventory_slot;   /* independent of room-local slot; zero is valid */
} OIObject;
typedef struct OITableEntry {
    int32_t id;                 /* global owner/state table index */
    bool present, owner_known, state_known;
    uint8_t owner, state;
} OITableEntry;
typedef struct OIContext {
    unsigned version;
    const OIObject *local_objects;
    size_t local_object_count;
    const OITableEntry *object_table;
    size_t object_table_count;
    int32_t global_object_count;
    bool object_table_known, local_table_known, inventory_known;
    const int32_t *inventory_ids;
    size_t inventory_slots;
    uint16_t inventory_count, inventory_capacity;
    bool ego_owner_known;
    uint8_t ego_owner;
    int32_t command_object;     /* v0 encoded typed ID */
} OIContext;
typedef struct OIRequest { OIOperation operation; int32_t resolved_id; int32_t secondary; bool nes_platform; } OIRequest;
typedef struct OIResult {
    OIStatus status; uint32_t needs; int32_t object_id, result_value;
    OILocation location; uint16_t local_slot; bool branch_taken;
    bool has_owner_delta, has_state_delta, has_preposition_delta;
    uint8_t owner_before, owner_after, state_before, state_after;
    uint8_t preposition_before, preposition_after;
    bool request_inventory_script, dirty_object_rect, clear_draw_queue;
    bool redraw_inventory;
    bool stop_object_script, remove_inventory_entry, nuke_floating_object;
    bool insert_inventory_entry, has_inventory_slot;
    uint16_t inventory_slot;
} OIResult;
OIStatus oi_resolve_identity(const OIContext *ctx, int32_t resolved_id, bool zero_uses_command_object, int32_t *out_id, OIKind *out_kind);
OIStatus oi_get_object_index(const OIContext *ctx, int32_t resolved_id, OIResult *out);
OIStatus oi_where_is(const OIContext *ctx, int32_t resolved_id, OIResult *out);
OIStatus oi_execute(const OIContext *ctx, const OIRequest *request, OIResult *out);
#endif
