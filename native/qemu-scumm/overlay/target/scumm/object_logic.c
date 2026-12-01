/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_logic.h"

/* References: ScummVM v2.9.0 engines/scumm/object.h:27-45,58-61;
 * object.cpp:289-324; script_v2.cpp:499-510,525-560;
 * script_v0.cpp:366-371. Inputs are already decoded/resolved: this module
 * does not implement bytecode, command-object fallback or game-specific hooks. */
ObjectLogicStatus object_logic_apply(unsigned version, uint16_t encoded_id,
    const ObjectLogicCatalog *catalog, ObjectLogicTables *tables,
    ObjectLogicField field, ObjectLogicOp op, unsigned operand, ObjectLogicDelta *out)
{
    uint16_t logical=encoded_id; ObjectLogicKind kind=OBJECT_LOGIC_FOREGROUND;
    const ObjectLogicEntry *entry=NULL; uint8_t *table, before, after;
    if (version>2 || !catalog || !tables || !out ||
        (catalog->count && !catalog->entries) || catalog->count>65536 ||
        tables->count>65536 || (unsigned)field>OBJECT_LOGIC_STATE || (unsigned)op>OBJECT_LOGIC_CLEAR ||
        operand>255 || (field==OBJECT_LOGIC_OWNER && (op==OBJECT_LOGIC_OR || op==OBJECT_LOGIC_CLEAR)))
        return OBJECT_LOGIC_INVALID;
    if (version==0) {
        unsigned type=encoded_id>>8;
        if (type>OBJECT_LOGIC_ACTOR) return OBJECT_LOGIC_INVALID;
        logical=encoded_id&255; kind=(ObjectLogicKind)type;
    }
    for (size_t i=0;i<catalog->count;i++) {
        const ObjectLogicEntry *e=&catalog->entries[i];
        if ((unsigned)e->kind>OBJECT_LOGIC_ACTOR || (version!=0 && e->kind!=OBJECT_LOGIC_FOREGROUND))
            return OBJECT_LOGIC_INVALID;
        if (e->logical_id==logical && e->kind==kind) {
            if (entry) return OBJECT_LOGIC_INVALID;
            entry=e;
        }
    }
    if (!entry || !entry->has_table) return OBJECT_LOGIC_MISSING;
    /* The reference indexes global tables by logical object number. */
    if (entry->kind!=OBJECT_LOGIC_FOREGROUND || entry->table_index!=logical ||
        entry->table_index>=tables->count) return OBJECT_LOGIC_INVALID;
    table=field==OBJECT_LOGIC_OWNER?tables->owner:tables->state;
    if (!table) return OBJECT_LOGIC_MISSING;
    before=table[entry->table_index]; after=before;
    if (op==OBJECT_LOGIC_SET) after=(uint8_t)operand;
    else if (op==OBJECT_LOGIC_OR) after=(uint8_t)(before|operand);
    else if (op==OBJECT_LOGIC_CLEAR) after=(uint8_t)(before & ~(uint8_t)operand);
    *out=(ObjectLogicDelta){logical,entry->table_index,kind,field,before,after};
    if (after==before) return OBJECT_LOGIC_UNCHANGED;
    table[entry->table_index]=after;
    return OBJECT_LOGIC_CHANGED;
}
