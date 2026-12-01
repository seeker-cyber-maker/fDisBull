/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_OBJECT_LOGIC_H
#define FDISBULL_SCUMM_OBJECT_LOGIC_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Pure scalar subset. Callers must account separately for inventory scripts,
 * object-script cancellation, dirty rectangles and game-specific getState
 * hooks (including copy protection). This is not setOwnerOf or pickupObject. */
typedef enum ObjectLogicStatus {
    OBJECT_LOGIC_INVALID, OBJECT_LOGIC_MISSING, OBJECT_LOGIC_UNCHANGED, OBJECT_LOGIC_CHANGED
} ObjectLogicStatus;
typedef enum ObjectLogicField { OBJECT_LOGIC_OWNER, OBJECT_LOGIC_STATE } ObjectLogicField;
typedef enum ObjectLogicOp { OBJECT_LOGIC_READ, OBJECT_LOGIC_SET, OBJECT_LOGIC_OR, OBJECT_LOGIC_CLEAR } ObjectLogicOp;
typedef enum ObjectLogicKind { OBJECT_LOGIC_FOREGROUND, OBJECT_LOGIC_BACKGROUND, OBJECT_LOGIC_ACTOR } ObjectLogicKind;
typedef struct ObjectLogicEntry {
    uint16_t logical_id, table_index;
    ObjectLogicKind kind;
    bool has_table;
} ObjectLogicEntry;
typedef struct ObjectLogicCatalog {
    const ObjectLogicEntry *entries;
    size_t count;
} ObjectLogicCatalog;
typedef struct ObjectLogicTables {
    uint8_t *owner, *state;
    size_t count;
} ObjectLogicTables;
typedef struct ObjectLogicDelta {
    uint16_t logical_id, table_index;
    ObjectLogicKind kind;
    ObjectLogicField field;
    uint8_t before, after;
} ObjectLogicDelta;
/* v0 typed IDs encode kind in the high byte and ID in the low byte;
 * v1/v2 identities are plain global IDs. The catalog must uniquely bind the
 * exact logical ID and type to its table index. No output changes on failure. */
ObjectLogicStatus object_logic_apply(unsigned version, uint16_t encoded_id,
    const ObjectLogicCatalog *catalog, ObjectLogicTables *tables,
    ObjectLogicField field, ObjectLogicOp op, unsigned operand, ObjectLogicDelta *out);
#endif
