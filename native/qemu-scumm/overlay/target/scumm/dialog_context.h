/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_DIALOG_CONTEXT_H
#define FDISBULL_DIALOG_CONTEXT_H
#include "text_narrator_coordinator.h"
#include "full_actor.h"
/* Owns dialog/message and virtual-screen dirty ranges only. No pixels,
 * inventory gfx usage bits, text buffer, variables, or audio queue. */
typedef struct {uint8_t version,dialect,maniac,demo,old256,color16,platform_profile,plain_ltr,plain_conversion,enhancements_disabled,translation_disabled;uint16_t screen_width;int32_t screen_top;uint16_t screen_id,strip_count;int32_t screen_topline,screen_height;char catalog_sha256[65];} DialogProfile;
typedef struct {DialogProfile profile;uint64_t epoch;NarratorMessage message,initial_message;TextUIState ui,initial_ui;int32_t top[TEXT_UI_MAX_STRIPS],bottom[TEXT_UI_MAX_STRIPS],initial_top[TEXT_UI_MAX_STRIPS],initial_bottom[TEXT_UI_MAX_STRIPS];const void *audio_module;uint64_t audio_config_generation;bool initialized;} DialogContext;
typedef enum {DIALOG_OK,DIALOG_INVALID,DIALOG_AUDIO_DEPENDENCY,DIALOG_STALE,DIALOG_CAPACITY} DialogStatus;
/* Caller supplies machine-owned absent audio configuration and persistent
 * speech authority. Constructor never derives speech state from the queue. */
DialogStatus dialog_init(DialogContext *,const DialogProfile *,uint64_t,const NarratorMessage *,const TextUIState *,const int32_t *,const int32_t *,const AudioHeadlessAdapter *,const AudioHeadlessNativeConfig *,const AudioTalkState *,bool resource_game_maniac,const FullActor *actor);
DialogStatus dialog_reset(DialogContext *,uint64_t expected_epoch,uint64_t next_epoch);
size_t dialog_snapshot_size(const DialogContext *);
bool dialog_snapshot_encode(const DialogContext *,uint8_t *,size_t);
TextUIVirtualScreen dialog_screen(DialogContext *);
#endif
