/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_TEXT_NARRATOR_COORDINATOR_H
#define FDISBULL_TEXT_NARRATOR_COORDINATOR_H
#include "text_ui_headless.h"
#include "text_print.h"
#include "audio_talk_idle.h"
#define NARRATOR_TRACE_MAX 1024
/* Native authority, versioned independently of text/vars/audio/UI. */
typedef struct {uint64_t epoch,generation;int32_t have_msg,talk_delay,msg_count,buffer_pos,v1_talking_actor,renderer_start_left,renderer_charset_id;bool keep_text,have_actor_speech_msg;uint16_t default_text_speed;uint8_t charset_color,renderer_color,string_slot_color;bool charset_disable_offsets_x,renderer_center,force_2byte_height;} NarratorMessage;
typedef enum {NC_OK,NC_INVALID,NC_STALE,NC_PROFILE,NC_SPEECH,NC_BACKGROUND,NC_LAYOUT,NC_CAPACITY} NarratorStatus;
typedef enum {NC_UI_CHANGE,NC_DIRTY_TOP,NC_DIRTY_BOTTOM,NC_RENDERER_FIELD,NC_SLOT_COLOR,NC_STOP_SOUND,NC_LOCAL_RESET,NC_RESTORE,NC_FOCUS,NC_TALK_ACTOR,NC_CHARSET_SETUP,NC_VAR_WRITE,NC_DISPLAY_SETUP,NC_GLYPH,NC_MSGCOUNT,NC_CURSOR,NC_DELAY,NC_BUFFER_POS,NC_HAVE_MSG,NC_KEEP_TEXT,NC_SPEECH_FLAG,NC_FINISH} NarratorTraceKind;
typedef struct {NarratorTraceKind kind;int32_t subject,before,after;} NarratorTrace;
typedef struct {
 unsigned profile_version,version,dialect;bool maniac,plain_ltr,no_shadow,features_known,old256,color16,demo_known,demo,capture_history;uint8_t platform_profile;
 uint16_t screen_width;int32_t screen_top,string_color,default_text_speed;
 const TextPrintState *text_live,*converted; /* verified same-dispatch prepared text state */
 const NarratorMessage *message;const TextUIState *ui;const TextUIVirtualScreen *screen;
 const AudioTalkState *speech;const AudioHeadlessAdapter *audio;const AudioHeadlessNativeConfig *audio_config;
 AudioTalkRequest audio_request;const int32_t *vars;size_t variable_count;
} NarratorRequest;
typedef struct {ActorLogicSource source;TextPrintState text_before,text_after;NarratorMessage before,after;TextUIState ui_before,ui_after;AudioTalkState speech_before,speech_after;uint16_t strips,screen_id;int32_t screen_topline,screen_height;int32_t before_top[TEXT_UI_MAX_STRIPS],before_bottom[TEXT_UI_MAX_STRIPS],after_top[TEXT_UI_MAX_STRIPS],after_bottom[TEXT_UI_MAX_STRIPS];int32_t vars_before[3],vars_after[3];uint16_t var_index[3],var_count;bool capture_history,history_truncated;size_t trace_count;NarratorTrace trace[NARRATOR_TRACE_MAX];} NarratorPlan;
/* Callback must verify canonical instruction, conversion, all live checkpoint
 * generations and source identities, including borrowed prepared text. */
typedef bool (*NarratorVerify)(const NarratorRequest *,void *);
typedef bool (*NarratorResetVerify)(const NarratorMessage *,const NarratorMessage *,uint64_t,void *);
/* Caller binds initial state to immutable catalog and coordinated reset. */
NarratorStatus narrator_message_reset(NarratorMessage *,const NarratorMessage *,uint64_t,NarratorResetVerify,void *);
NarratorStatus narrator_plan(const NarratorRequest *,NarratorVerify,AudioTalkVerify,void *,NarratorPlan *);
/* Caller serializes access. All inputs revalidated before any write. */
NarratorStatus narrator_commit(const NarratorRequest *,NarratorVerify,AudioTalkVerify,void *,const NarratorPlan *,TextPrintState *,NarratorMessage *,TextUIState *,TextUIVirtualScreen *,AudioTalkState *,int32_t *);
#endif
