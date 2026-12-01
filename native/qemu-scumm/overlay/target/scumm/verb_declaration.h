/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_VERB_DECLARATION_H
#define FDB_VERB_DECLARATION_H
#include "verb_authority.h"
#include "verb_complement.h"
/* Immutable catalog model; live Runtime and provenance remain authoritative. */
typedef struct VerbDeclaration {
 ScummVerbProfile profile;ScummVerb verbs[SCUMM_VERBS];ScummVerbProvenance provenance;
 VerbComplementSlot complement[SCUMM_VERBS];uint16_t verb_mouse_over;
} VerbDeclaration;
#endif
