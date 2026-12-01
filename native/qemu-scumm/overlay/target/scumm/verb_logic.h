/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_VERB_LOGIC_H
#define FDB_SCUMM_VERB_LOGIC_H

#include "early.h"

enum ScummVerbGame { VERB_GAME_OTHER, VERB_GAME_MANIAC };
enum ScummVerbEffect {
    VERB_EFFECT_NONE = 0,
    VERB_EFFECT_NUKE_NAME_RESOURCE = 1u << 0,
    VERB_EFFECT_REDRAW_SLOT = 1u << 1,
    VERB_EFFECT_REFRESH_HOVER = 1u << 2,
    VERB_EFFECT_COPY_INLINE_NAME = 1u << 3
};
enum ScummVerbResult {
    VERB_LOGIC_OK,
    VERB_LOGIC_INVALID,
    VERB_LOGIC_NEEDS_CONTEXT,
    VERB_LOGIC_STALE,
    VERB_LOGIC_COUNTER_EXHAUSTED
};

/* Values must come from the admitted native game/UI profile. The helper does
 * not infer platform, game ID, charset, or enhancement settings from bytes. */
typedef struct ScummVerbProfile {
    uint8_t version, dialect, game, game_version, demo;
    uint8_t charset, highlight_color;
    uint8_t italian_language, italian_text_fix_enabled;
    uint8_t name_translation_known, name_translation_enabled;
} ScummVerbProfile;

/* Provenance sidecar only: ScummRuntime.verbs remains the sole mutable verb
 * table. Name spans point into this immutable executable source identity. */
typedef struct ScummVerbNameSource {
    uint32_t view_id;
    uint64_t slot_generation;
    char code_sha256[65];
    uint8_t valid;
} ScummVerbNameSource;
typedef struct ScummVerbProvenance {
    ScummVerbNameSource names[SCUMM_VERBS];
} ScummVerbProvenance;

typedef struct ScummVerbPlan {
    uint32_t instruction_pc;
    uint64_t before_ui_revision;
    uint16_t slot;
    uint8_t effects, operation, redraw_calls, hover_calls;
    ScummVerb before, after;
    ScummVerbNameSource before_source, after_source;
} ScummVerbPlan;

/* resolved[] is the exact same-dispatch canonical resolver output, in
 * ScummInsn.arg order. Plan is read-only; commit is synchronous and rejects
 * a changed slot/revision. The host must execute the typed effects through
 * its existing UI/resource authority before retiring the instruction. */
enum ScummVerbResult scumm_verb_plan(
    const ScummVerbProfile *profile, const ScummInsn *insn,
    const uint8_t *code, size_t code_len,
    const int32_t *resolved, size_t resolved_count,
    const ScummVerbNameSource *current_source,
    const ScummRuntime *runtime, const ScummVerbProvenance *provenance,
    ScummVerbPlan *plan);
/* Full-profile callers must supply an admitted verb authority; these do not
 * enable or imply any of the legacy runtime resource capabilities. */
enum ScummVerbResult scumm_verb_plan_full(
    const ScummVerbProfile *, const ScummInsn *, const uint8_t *, size_t,
    const int32_t *, size_t, const ScummVerbNameSource *,
    const ScummRuntime *, const ScummVerbProvenance *, ScummVerbPlan *);
enum ScummVerbResult scumm_verb_commit_full(
    const ScummVerbPlan *, ScummRuntime *, ScummVerbProvenance *);

enum ScummVerbResult scumm_verb_commit(
    const ScummVerbPlan *plan, ScummRuntime *runtime,
    ScummVerbProvenance *provenance);

#endif
