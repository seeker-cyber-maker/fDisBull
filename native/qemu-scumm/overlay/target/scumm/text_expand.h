/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_EXPAND_H
#define FDISBULL_SCUMM_TEXT_EXPAND_H
#include "verb_logic.h"
#include "actor_name.h"
#include "actor_logic.h"
#include "text_logic.h"
/* Private expansion of top-level v1/v2 parse-string control 5/6/7, not a
 * bytecode interpreter or rendering API. V0 top-level bytes are literals;
 * recursive resource controls and v0 builtin actor names remain unsupported. Caller proves same-dispatch source, native live tables,
 * variable generation and immutable view identity; output bytes stay private.
 * Caller applies the original token append_space separately, and must rerun
 * and compare this read-only expansion at its outer atomic commit. */
typedef enum { TE_READY,TE_INVALID,TE_STALE,TE_BAD_VARIABLE,TE_BAD_ACTOR,TE_CAPACITY,TE_NEEDS_VERB_TABLE,TE_NEEDS_VERB_RESOURCE,TE_NEEDS_ACTOR_CONTEXT,TE_NEEDS_ACTOR_NAMES,TE_NEEDS_OBJECT_OVERRIDES,TE_NEEDS_V0_BUILTIN_NAME,TE_NEEDS_NESTED_CONTROL } TextExpandStatus;
typedef struct {const uint8_t *bytes;size_t size;uint32_t resource_kind,resource_id,body_offset;char resource_sha256[65];} TextExpandView;
typedef struct {
 unsigned version,dialect,control;uint16_t variable_index;ActorLogicSource source;ScummInsn insn;TextLogicToken token;uint64_t variable_generation;
 const int32_t *variables;size_t variable_count;
 const ScummRuntime *runtime;const ScummVerbProvenance *verb_names;uint64_t verb_generation;bool full_verb_authority;
 const ActorNameEntry *actor_names;size_t actor_count;char actor_names_sha256[65];
} TextExpandRequest;
typedef struct {uint8_t bytes[511];size_t size;int32_t resolved;uint16_t selected_slot;uint32_t source_view_id,source_start,source_size,source_resource_kind,source_resource_id,source_body_offset,source_body_size;char source_code_sha256[65],source_resource_sha256[65];uint64_t variable_generation;} TextExpandResult;
typedef bool (*TextExpandVerify)(const TextExpandRequest *,void *);
typedef bool (*TextExpandVerbView)(const ScummVerbNameSource *,TextExpandView *,void *);
typedef bool (*TextExpandActorView)(const ActorNameSource *,TextExpandView *,void *);
TextExpandStatus text_expand(const TextExpandRequest *,TextExpandVerify,TextExpandVerbView,TextExpandActorView,void *,TextExpandResult *);
#endif
