/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_logic.h"
#include "handler_registry.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static ScummVerbProfile profile(unsigned version, unsigned dialect,
                                unsigned game)
{
    ScummVerbProfile p = {0};
    p.version = p.game_version = (uint8_t)version;
    p.dialect = (uint8_t)dialect;
    p.game = (uint8_t)game;
    p.charset = 3;
    p.highlight_color = 14;
    p.name_translation_known = 1;
    return p;
}

static ScummVerbNameSource source(void)
{
    ScummVerbNameSource s = {0};
    s.valid = 1; s.view_id = (1u << 28) + 9; s.slot_generation = 0;
    memcpy(s.code_sha256, "0123456789abcdef0123456789abcdef"
                           "0123456789abcdef0123456789abcdef", 65);
    return s;
}

static ScummInsn new_insn(uint8_t *code, size_t n, unsigned id,
                          unsigned selector, unsigned prep,
                          int32_t *resolved)
{
    ScummInsn i = {0};
    code[0] = 0x7a; code[1] = (uint8_t)id;
    code[2] = 2; code[3] = 3; code[4] = (uint8_t)selector;
    code[5] = (uint8_t)prep; code[6] = 'G'; code[7] = 0xff;
    code[8] = 0x44; code[9] = 0;
    i.pc = 0; i.next = (uint32_t)n; i.size = (uint32_t)n;
    i.payload_pc = 2; i.payload_size = (uint32_t)n - 2;
    i.opcode = code[0]; i.handler_id = SCUMM_HANDLER_O2_VERBOPS;
    i.op = S_VERB; i.subop = (uint8_t)id; i.count = 3;
    i.arg[0] = (ScummArg){(uint16_t)id, S_IMM, 1};
    i.arg[1] = (ScummArg){(uint16_t)selector, S_IMM, 1};
    i.arg[2] = (ScummArg){(uint16_t)prep, S_IMM, 1};
    resolved[0] = (int32_t)id; resolved[1] = (int32_t)selector;
    resolved[2] = (int32_t)prep;
    return i;
}

static ScummInsn mode_insn(uint8_t *code, unsigned id, unsigned mode,
                           int32_t *resolved)
{
    ScummInsn i = {0};
    code[0] = 0x7a; code[1] = 255; code[2] = (uint8_t)id;
    code[3] = (uint8_t)mode;
    i.pc = 0; i.next = 4; i.size = 4; i.opcode = code[0];
    i.handler_id = SCUMM_HANDLER_O2_VERBOPS; i.op = S_VERB; i.subop = 255;
    i.count = 3;
    i.arg[0] = (ScummArg){255, S_IMM, 1};
    i.arg[1] = (ScummArg){(uint16_t)id, S_IMM, 1};
    i.arg[2] = (ScummArg){(uint16_t)mode, S_IMM, 1};
    resolved[0] = 255; resolved[1] = (int32_t)id;
    resolved[2] = (int32_t)mode;
    return i;
}

static ScummInsn delete_insn(uint8_t *code, unsigned selector,
                             int32_t *resolved)
{
    ScummInsn i = {0};
    code[0] = 0x7a; code[1] = 0; code[2] = (uint8_t)selector;
    i.pc = 0; i.next = 3; i.size = 3; i.opcode = code[0];
    i.handler_id = SCUMM_HANDLER_O2_VERBOPS; i.op = S_VERB; i.subop = 0;
    i.count = 2;
    i.arg[0] = (ScummArg){0, S_IMM, 1};
    i.arg[1] = (ScummArg){(uint16_t)selector, S_IMM, 1};
    resolved[0] = 0; resolved[1] = (int32_t)selector;
    return i;
}

static void create_profile_matrix(void)
{
    uint8_t code[16] = {0}; int32_t values[3];
    ScummInsn i = new_insn(code, 10, 7, 0, 5, values);
    ScummRuntime r = {0}; r.enabled = 1;
    ScummVerbProvenance provenance = {0}; ScummVerbNameSource origin = source();
    ScummVerbPlan plan;
    ScummVerbProfile p = profile(2, SCUMM_DIALECT_CLASSIC, VERB_GAME_OTHER);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 1 && plan.after.id == 7 && plan.after.x == 16 && plan.after.y == 24);
    assert(plan.after.color == 2 && plan.after.hicolor == 14 && plan.after.dimcolor == 8);
    assert(plan.after.charset == 3 && plan.after.prep == 5 && plan.after.key == 'q');
    assert(plan.after.name_pc == 6 && plan.after.name_size == 3);
    assert(plan.effects == (VERB_EFFECT_NUKE_NAME_RESOURCE | VERB_EFFECT_COPY_INLINE_NAME |
                            VERB_EFFECT_REDRAW_SLOT | VERB_EFFECT_REFRESH_HOVER));
    assert(plan.redraw_calls == 1 && plan.hover_calls == 1);
    assert(r.verbs[1].id == 0 && r.ui_revision == 0);
    assert(scumm_verb_commit(&plan, &r, &provenance) == VERB_LOGIC_OK);
    assert(r.verbs[1].id == 7 && r.ui_revision == 1);
    assert(provenance.names[1].valid && provenance.names[1].view_id == origin.view_id);

    i = new_insn(code, 10, 7, 0, 5, values);
    p = profile(2, SCUMM_DIALECT_NES, VERB_GAME_OTHER);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.after.x == 24 && plan.after.y == 24);
    assert(plan.after.color == 1 && plan.after.hicolor == 1 && plan.after.dimcolor == 1);
    assert(plan.after.key == 'q');

    p = profile(1, SCUMM_DIALECT_C64, VERB_GAME_MANIAC);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.after.x == 16 && plan.after.y == 32);
    assert(plan.after.color == 5 && plan.after.hicolor == 7 && plan.after.dimcolor == 11);
    assert(plan.after.key == 'q');
    p = profile(1, SCUMM_DIALECT_NES, VERB_GAME_MANIAC);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.after.x == 24 && plan.after.y == 24); /* NES suppresses Maniac's v1 y offset. */

    p = profile(2, SCUMM_DIALECT_CLASSIC, VERB_GAME_MANIAC);
    p.italian_language = p.italian_text_fix_enabled = 1;
    i = new_insn(code, 10, 7, 14, 5, values);
    code[3] = 200; /* y=1600 before the pinned Italian enhancement. */
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 15 && plan.after.y == 168);

    i = new_insn(code, 10, 7, 20, 5, values);
    i.opcode = code[0] = 0xfa; /* decoder marks selector as one-byte VAR */
    i.arg[1].kind = S_VAR; i.arg[1].value = 20; values[1] = 98;
    p = profile(2, SCUMM_DIALECT_CLASSIC, VERB_GAME_OTHER);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 99 && plan.after.id == 7);
    values[1] = 99;
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_INVALID);
    values[1] = 257; /* Full variable values are bounded before any byte conversion. */
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_INVALID);
}

static void mode_delete_and_atomicity(void)
{
    uint8_t code[8] = {0}; int32_t values[3]; ScummVerbPlan plan;
    ScummRuntime r = {0}; r.enabled = 1; ScummVerbProvenance provenance = {0};
    r.verbs[2].id = 23; r.verbs[2].saveid = 1; r.verbs[2].mode = 4;
    r.verbs[5].id = 23; r.verbs[5].saveid = 0; r.verbs[5].mode = 2;
    ScummVerbProfile p = profile(2, SCUMM_DIALECT_CLASSIC, VERB_GAME_OTHER);
    ScummInsn i = mode_insn(code, 23, 255, values);
    assert(scumm_verb_plan(&p, &i, code, 4, values, 3, NULL, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 5 && plan.after.mode == 255 && r.verbs[5].mode == 2);
    assert(scumm_verb_commit(&plan, &r, &provenance) == VERB_LOGIC_OK);
    assert(r.verbs[5].mode == 255 && r.ui_revision == 1);
    i = mode_insn(code, 23, 9, values); values[1] = 256;
    assert(scumm_verb_plan(&p, &i, code, 4, values, 3, NULL, &r, &provenance, &plan) == VERB_LOGIC_INVALID);

    r.verbs[5].x = 98; r.verbs[5].name_pc = 9; r.verbs[5].name_size = 7;
    r.verbs[5].saveid = 4;
    provenance.names[5] = source();
    i = delete_insn(code, 4, values);
    assert(scumm_verb_plan(&p, &i, code, 3, values, 2, NULL, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 5 && plan.after.id == 0 && plan.after.mode == 0);
    assert(plan.after.saveid == 0 && plan.after.name_pc == 0 && plan.after.name_size == 0);
    assert(plan.after.x == 98 && (plan.effects & VERB_EFFECT_NUKE_NAME_RESOURCE));
    assert(scumm_verb_commit(&plan, &r, &provenance) == VERB_LOGIC_OK);
    assert(!provenance.names[5].valid);

    r.verbs[6].id = 88; /* normal unsaved slot: killVerb does an inner redraw */
    i = delete_insn(code, 5, values);
    assert(scumm_verb_plan(&p, &i, code, 3, values, 2, NULL, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.redraw_calls == 2 && plan.hover_calls == 2);

    i = mode_insn(code, 23, 9, values);
    assert(scumm_verb_plan(&p, &i, code, 4, values, 3, NULL, &r, &provenance, &plan) == VERB_LOGIC_OK);
    assert(plan.slot == 0); /* lookup miss follows getVerbSlot() */
    r.verbs[0].mode = 17;
    assert(scumm_verb_commit(&plan, &r, &provenance) == VERB_LOGIC_STALE);
}

static void rejection_is_atomic(void)
{
    uint8_t code[16] = {0}; int32_t values[3]; ScummVerbPlan plan;
    ScummRuntime r = {0}; r.enabled = 1; r.verbs[1].id = 12;
    ScummVerbProvenance provenance = {0}; ScummVerbNameSource origin = source();
    ScummVerb before = r.verbs[1]; ScummVerbProfile p = profile(2, 0, VERB_GAME_OTHER);
    ScummInsn i = new_insn(code, 10, 7, 99, 5, values);
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_INVALID);
    assert(memcmp(&r.verbs[1], &before, sizeof(before)) == 0 && r.ui_revision == 0);
    i = new_insn(code, 10, 7, 0, 5, values);
    values[1] = 257; /* No selector truncation into a valid byte/slot. */
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_INVALID);
    values[1] = 0; code[9] = 1; /* Name extent must end in canonical NUL. */
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_INVALID);
    code[9] = 0; values[1] = 0;
    p.version = 0; p.game_version = 0;
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_NEEDS_CONTEXT);
    p = profile(2, 0, VERB_GAME_OTHER); r.ui_revision = UINT64_MAX;
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_COUNTER_EXHAUSTED);
    r.ui_revision = 0; p.name_translation_known = 0;
    assert(scumm_verb_plan(&p, &i, code, 10, values, 3, &origin, &r, &provenance, &plan) == VERB_LOGIC_NEEDS_CONTEXT);
}

int main(void)
{
    create_profile_matrix();
    mode_delete_and_atomicity();
    rejection_is_atomic();
    puts("source-bound early verb logic: ok");
    return 0;
}
