/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_DIALOG_CATALOG_H
#define FDISBULL_DIALOG_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "dialog_context.h"
typedef struct DialogDeclaration {DialogProfile profile;uint64_t epoch;NarratorMessage message;TextUIState ui;int32_t top[TEXT_UI_MAX_STRIPS],bottom[TEXT_UI_MAX_STRIPS];} DialogDeclaration;
bool dialog_catalog_parse(const QDict *,unsigned,unsigned,uint64_t,const char [65],DialogDeclaration **,Error **);
bool dialog_catalog_finalize(const DialogDeclaration *,const AudioHeadlessAdapter *,const AudioHeadlessNativeConfig *,const AudioTalkState *,bool resource_game_maniac,const FullActor *actor,DialogContext **,Error **);
void dialog_catalog_free(DialogContext *);
void dialog_declaration_free(DialogDeclaration *);
#endif
