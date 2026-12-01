/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_AUDIO_TALK_IDLE_H
#define FDISBULL_AUDIO_TALK_IDLE_H
#include "audio_headless.h"
/* Sole live speech authority, separate from the existing queue/CD fields.
 * handle_state is UNKNOWN=0, INACTIVE=1, ACTIVE=2; no inference from queue.
 * Native machine setup (not QMP replies) supplies and maintains this state. */
typedef struct { uint64_t epoch,generation;uint8_t digi_mode,handle_state; } AudioTalkState;
typedef struct { ActorLogicSource source;uint64_t epoch,speech_generation,audio_generation,config_generation; } AudioTalkRequest;
typedef struct { AudioTalkRequest request;AudioTalkState before,after; } AudioTalkPlan;
typedef enum { AUDIO_TALK_READY,AUDIO_TALK_INVALID,AUDIO_TALK_STALE,AUDIO_TALK_NEEDS_BACKEND,AUDIO_TALK_NEEDS_SPEECH,AUDIO_TALK_CAPACITY } AudioTalkStatus;
typedef bool (*AudioTalkVerify)(const AudioTalkRequest *,void *);
/* Classic v0-v2 idle Sound::stopTalkSound then stopTalk's mode=EMPTY.
 * Active/unknown mode, handle or device remains a dependency; no external
 * action is performed or acknowledged by this helper. */
AudioTalkStatus audio_talk_idle_plan(const AudioTalkState *,const AudioHeadlessAdapter *,const AudioHeadlessNativeConfig *,const AudioTalkRequest *,AudioTalkVerify,void *,AudioTalkPlan *);
AudioTalkStatus audio_talk_idle_commit(AudioTalkState *,const AudioHeadlessAdapter *,const AudioHeadlessNativeConfig *,const AudioTalkRequest *,AudioTalkVerify,void *,const AudioTalkPlan *);
#define AUDIO_TALK_SNAPSHOT_SIZE 19
bool audio_talk_snapshot_encode(const AudioTalkState *,uint8_t *,size_t);
AudioTalkStatus audio_talk_idle_reset(AudioTalkState *,const AudioTalkState *,uint64_t next_epoch);
#endif
