/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_logic.h"
#include "handler_registry.h"
#include "source_view.h"

#include <string.h>

static bool valid_profile(const ScummVerbProfile *p)
{
    if (!p || (p->version != 1 && p->version != 2) ||
        p->version != p->game_version || p->dialect > SCUMM_DIALECT_C64 ||
        p->game > VERB_GAME_MANIAC || p->demo > 1 ||
        p->italian_language > 1 || p->italian_text_fix_enabled > 1 ||
        p->name_translation_known > 1 || p->name_translation_enabled > 1)
        return false;
    return true;
}

static bool valid_source(const ScummVerbNameSource *s)
{
    if (!s || !s->valid || !s->view_id || s->view_id > SCUMM_VIEW_ID_MAX)
        return false;
    for (unsigned k = 0; k < 64; ++k) {
        unsigned char c = (unsigned char)s->code_sha256[k];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
            return false;
    }
    return s->code_sha256[64] == '\0';
}

static bool direct_operands_match(const ScummInsn *i, const int32_t *v,
                                  size_t n)
{
    if (!v || n != i->count)
        return false;
    for (size_t k = 0; k < n; ++k) {
        if (i->arg[k].kind != S_VAR && v[k] != (int32_t)i->arg[k].value)
            return false;
    }
    return true;
}

static unsigned find_unsaved_verb(const ScummRuntime *r, int32_t id)
{
    for (unsigned k = 1; k < SCUMM_VERBS; ++k)
        if ((int32_t)r->verbs[k].id == id && r->verbs[k].saveid == 0)
            return k;
    return 0;
}

static bool validate_instruction(const ScummInsn *i, const uint8_t *code,
                                 size_t len, const int32_t *resolved,
                                 size_t resolved_count)
{
    if (!i || !code || i->op != S_VERB || i->fault != S_OK ||
        i->handler_id != SCUMM_HANDLER_O2_VERBOPS || i->pc >= len ||
        i->size == 0 || i->size > len - i->pc ||
        i->next != i->pc + i->size || code[i->pc] != i->opcode ||
        i->size < 2 || code[i->pc + 1] != i->subop ||
        !direct_operands_match(i, resolved, resolved_count))
        return false;

    if (i->subop == 0) {
        return i->count == 2 && i->arg[1].kind != S_DEST &&
               i->payload_size == 0 && i->payload_pc == 0;
    }
    if (i->subop == 255) {
        return i->count == 3 && i->arg[1].kind != S_DEST &&
               i->arg[2].kind == S_IMM && resolved[1] >= 0 &&
               resolved[1] <= 255 && resolved[2] >= 0 && resolved[2] <= 255 &&
               i->payload_size == 0 && i->payload_pc == 0;
    }
    if (i->count != 3 || i->arg[1].kind == S_DEST ||
        i->arg[2].kind != S_IMM || resolved[1] < 0 || resolved[1] >= 99 ||
        resolved[2] < 0 || resolved[2] > 255 || i->payload_size < 5 ||
        i->payload_pc < i->pc + 2 || i->payload_pc > i->next ||
        i->payload_size > i->next - i->payload_pc ||
        i->payload_pc + i->payload_size != i->next ||
        i->payload_size - 5 > UINT16_MAX)
        return false;

    /* The canonical decoder already parsed resource-string escapes. This
     * verifies only its promised terminator and extent, not a second format. */
    return code[i->payload_pc + i->payload_size - 1] == 0;
}

static enum ScummVerbResult verb_plan(
    const ScummVerbProfile *profile, const ScummInsn *insn,
    const uint8_t *code, size_t code_len,
    const int32_t *resolved, size_t resolved_count,
    const ScummVerbNameSource *current_source,
    const ScummRuntime *runtime, const ScummVerbProvenance *provenance,
    ScummVerbPlan *plan, bool full_authority)
{
    if (!valid_profile(profile))
        return VERB_LOGIC_NEEDS_CONTEXT;
    if (!runtime || !provenance || !plan || !validate_instruction(insn, code, code_len,
                                                    resolved, resolved_count))
        return VERB_LOGIC_INVALID;
    if (!runtime->enabled && !full_authority)
        return VERB_LOGIC_NEEDS_CONTEXT;
    if (runtime->ui_revision == UINT64_MAX)
        return VERB_LOGIC_COUNTER_EXHAUSTED;
    if (insn->subop != 0 && insn->subop != 255 &&
        !valid_source(current_source))
        return VERB_LOGIC_NEEDS_CONTEXT;
    if (insn->subop != 0 && insn->subop != 255 &&
        (!profile->name_translation_known || profile->name_translation_enabled))
        return VERB_LOGIC_NEEDS_CONTEXT;

    unsigned slot;
    if (insn->subop != 255) {
        if (resolved[1] < 0 || resolved[1] >= (int32_t)(SCUMM_VERBS - 1))
            return VERB_LOGIC_INVALID;
        slot = (unsigned)resolved[1] + 1;
    } else {
        slot = find_unsaved_verb(runtime, resolved[1]);
    }

    memset(plan, 0, sizeof(*plan));
    plan->instruction_pc = insn->pc;
    plan->before_ui_revision = runtime->ui_revision;
    plan->slot = (uint16_t)slot;
    plan->operation = insn->subop == 0 ? 0 : insn->subop == 255 ? 255 : 1;
    plan->before = runtime->verbs[slot];
    plan->after = plan->before;
    plan->before_source = provenance->names[slot];
    plan->after_source = plan->before_source;
    plan->effects = VERB_EFFECT_REDRAW_SLOT | VERB_EFFECT_REFRESH_HOVER;
    plan->redraw_calls = 1;
    plan->hover_calls = 1;

    if (insn->subop == 0) {
        /* killVerb clears only the active identity/mode/save owner, then
         * nukeResource(rtVerb, slot) releases the verb-name resource. */
        plan->after.id = 0;
        plan->after.mode = 0;
        plan->after.saveid = 0;
        plan->after.name_pc = 0;
        plan->after.name_size = 0;
        memset(&plan->after_source, 0, sizeof(plan->after_source));
        plan->effects |= VERB_EFFECT_NUKE_NAME_RESOURCE;
        /* killVerb draws and refreshes hover itself for unsaved verbs in
         * these <=v6 engines; o2_verbOps then does both once more. */
        if (plan->before.saveid == 0) {
            plan->redraw_calls = 2;
            plan->hover_calls = 2;
        }
    } else if (insn->subop == 255) {
        plan->after.mode = (uint8_t)resolved[2];
    } else {
        static const uint8_t classic_keys[] = "qwertasdfgzxcvb";
        static const uint8_t nes_keys[] = "qwerasdfzxcv";
        int32_t x = (int32_t)code[insn->payload_pc] * 8;
        int32_t y = (int32_t)code[insn->payload_pc + 1] * 8;
        ScummVerb next;

        memset(&next, 0, sizeof(next));
        if (profile->dialect == SCUMM_DIALECT_NES)
            x += 8;
        else if (profile->game == VERB_GAME_MANIAC && profile->version == 1)
            y += 8;
        if (profile->dialect == SCUMM_DIALECT_NES) {
            next.color = next.hicolor = next.dimcolor = 1;
        } else if (profile->dialect == SCUMM_DIALECT_C64) {
            next.color = 5;
            next.hicolor = 7;
            next.dimcolor = 11;
        } else {
            next.color = (profile->game == VERB_GAME_MANIAC && profile->demo) ? 13 : 2;
            next.hicolor = profile->highlight_color;
            next.dimcolor = 8;
        }
        if (profile->game == VERB_GAME_MANIAC && profile->version == 2 &&
            profile->italian_language && profile->italian_text_fix_enabled &&
            slot == 15 && y == 1600)
            y = 168;

        next.id = insn->subop;
        next.x = (uint16_t)x;
        next.y = (uint16_t)y;
        next.type = 0; /* kTextVerbType in the early engine */
        next.charset = profile->charset;
        next.mode = 1;
        next.saveid = 0;
        next.key = slot <= (profile->dialect == SCUMM_DIALECT_NES ?
                            sizeof(nes_keys) - 1 : sizeof(classic_keys) - 1) ?
                   (profile->dialect == SCUMM_DIALECT_NES ?
                    nes_keys[slot - 1] : classic_keys[slot - 1]) : 0;
        next.center = 0;
        next.imgindex = 0;
        next.prep = (uint8_t)resolved[2];
        next.name_pc = insn->payload_pc + 4;
        next.name_size = (uint16_t)(insn->payload_size - 5);
        plan->after = next;
        plan->after_source = *current_source;
        plan->effects |= VERB_EFFECT_NUKE_NAME_RESOURCE |
                         VERB_EFFECT_COPY_INLINE_NAME;
    }
    return VERB_LOGIC_OK;
}

enum ScummVerbResult scumm_verb_plan(const ScummVerbProfile *p,const ScummInsn *i,const uint8_t *code,size_t size,const int32_t *r,size_t n,const ScummVerbNameSource *source,const ScummRuntime *runtime,const ScummVerbProvenance *provenance,ScummVerbPlan *plan)
{return verb_plan(p,i,code,size,r,n,source,runtime,provenance,plan,false);}
enum ScummVerbResult scumm_verb_plan_full(const ScummVerbProfile *p,const ScummInsn *i,const uint8_t *code,size_t size,const int32_t *r,size_t n,const ScummVerbNameSource *source,const ScummRuntime *runtime,const ScummVerbProvenance *provenance,ScummVerbPlan *plan)
{return verb_plan(p,i,code,size,r,n,source,runtime,provenance,plan,true);}

static enum ScummVerbResult verb_commit(const ScummVerbPlan *plan,
                                       ScummRuntime *runtime,
                                       ScummVerbProvenance *provenance,bool full_authority)
{
    if (!plan || !runtime || !provenance || plan->slot >= SCUMM_VERBS)
        return VERB_LOGIC_INVALID;
    if (!runtime->enabled && !full_authority)
        return VERB_LOGIC_NEEDS_CONTEXT;
    if (runtime->ui_revision == UINT64_MAX)
        return VERB_LOGIC_COUNTER_EXHAUSTED;
    if (runtime->ui_revision != plan->before_ui_revision ||
        memcmp(&runtime->verbs[plan->slot], &plan->before,
               sizeof(plan->before)) != 0 ||
        memcmp(&provenance->names[plan->slot], &plan->before_source,
               sizeof(plan->before_source)) != 0)
        return VERB_LOGIC_STALE;
    if (plan->after.name_pc && !valid_source(&plan->after_source))
        return VERB_LOGIC_INVALID;
    runtime->verbs[plan->slot] = plan->after;
    provenance->names[plan->slot] = plan->after_source;
    ++runtime->ui_revision;
    return VERB_LOGIC_OK;
}

enum ScummVerbResult scumm_verb_commit(const ScummVerbPlan *plan,ScummRuntime *runtime,ScummVerbProvenance *provenance)
{return verb_commit(plan,runtime,provenance,false);}
enum ScummVerbResult scumm_verb_commit_full(const ScummVerbPlan *plan,ScummRuntime *runtime,ScummVerbProvenance *provenance)
{return verb_commit(plan,runtime,provenance,true);}
