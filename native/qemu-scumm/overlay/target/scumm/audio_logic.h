/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_AUDIO_LOGIC_H
#define FDISBULL_SCUMM_AUDIO_LOGIC_H
#include "actor_logic.h"
typedef struct AudioQueueEntry {
 int16_t sound;int32_t offset;int16_t channel,flags,freq,pan,volume;
} AudioQueueEntry;
typedef struct AudioLogicState {
 unsigned version;ActorLogicDialect dialect;uint64_t reset_epoch,generation,last_operation;
 uint8_t queue_pos;AudioQueueEntry queue[10];uint32_t last_sound;
 int16_t cd_sound;int32_t music_timer;uint32_t replacement_start;
 bool external_uncertain;
} AudioLogicState;
typedef struct AudioCatalogContext {AudioLogicState current,initial;char catalog_sha256[65];} AudioCatalogContext;
typedef enum AudioLogicOp { AUDIO_START_SOUND,AUDIO_START_MUSIC,AUDIO_STOP_SOUND,
 AUDIO_STOP_ALL,AUDIO_IS_RUNNING } AudioLogicOp;
typedef enum AudioLogicStatus { AUDIO_APPLIED,AUDIO_VALUE,AUDIO_PENDING_DRIVER,
 AUDIO_PENDING_OBSERVATION,AUDIO_PENDING_RESOURCE,AUDIO_QUEUE_FULL,AUDIO_INVALID,
 AUDIO_EXTERNAL_UNCERTAIN } AudioLogicStatus;
typedef struct AudioLogicRequest {
 ActorLogicSource source;uint64_t reset_epoch,state_generation,operation_id,resource_generation;
 unsigned version;ActorLogicDialect dialect;AudioLogicOp op;int32_t sound;
 bool game_hooks_disabled;
} AudioLogicRequest;
typedef enum AudioDeviceAction { AUDIO_DEVICE_STOP_ID,AUDIO_DEVICE_STOP_ALL } AudioDeviceAction;
typedef struct AudioDeviceCommand {
 AudioLogicRequest request;AudioDeviceAction action;bool stop_cd;int16_t cd_before;
} AudioDeviceCommand;
typedef enum AudioDeviceResult { AUDIO_DEVICE_APPLIED,AUDIO_DEVICE_NOT_APPLIED,AUDIO_DEVICE_PARTIAL_UNKNOWN } AudioDeviceResult;
/* This callback must execute the actual in-process device operation; a user
 * supplied acknowledgement is not an implementation. Partial failures are
 * explicitly uncertain and must not be retried blindly. */
typedef AudioDeviceResult (*AudioExecuteDevice)(const AudioDeviceCommand *,void *);
typedef struct AudioObservation {
 AudioLogicRequest request;uint64_t observation_generation;
 bool cd_known,cd_running,mixer_known,mixer_active,midi_known,midi_contains;
 bool music_engine_known,music_engine_present,music_known;int32_t music_status;
} AudioObservation;
/* Adapter validates that a live device observation belongs to this exact
 * request and current device generation; fabricated replies are not accepted. */
typedef bool (*AudioVerifyObservation)(const AudioObservation *,void *);
typedef bool (*AudioResourceLoaded)(int32_t sound,uint64_t resource_generation,bool *loaded,void *opaque);
typedef struct AudioLogicResult {
 AudioLogicStatus status;AudioLogicRequest request;int32_t value;
 uint8_t queue_before,queue_after;uint32_t last_sound_before,last_sound_after;
 bool timer_written,last_sound_var_written;int32_t timer_before,last_sound_var_before;
 AudioDeviceCommand device;
} AudioLogicResult;
/* CPU validates decoded instruction/source/slot; operations check current
 * epoch/generation and full-width operands. Timer/last-sound variable writes
 * bypass writeVar: v1/v2 use VAR17/37, v0 has neither.
 * Start queues only: it does not claim playback. */
AudioLogicResult audio_logic_apply(AudioLogicState *state,const AudioLogicRequest *request,
 int32_t *vars,size_t variable_count,AudioExecuteDevice device,void *opaque);
AudioLogicResult audio_logic_query(const AudioLogicState *state,const AudioLogicRequest *request,
 const AudioObservation *observation,AudioVerifyObservation verify,
 bool sound_count_known,uint32_t sound_count,AudioResourceLoaded resource,void *opaque);
/* Restores admitted initial logical state at a strictly newer epoch while
 * preserving monotonic operation IDs and any external uncertainty; no device cleanup is claimed. */
bool audio_logic_reset(AudioLogicState *state,const AudioLogicState *initial,uint64_t new_epoch);
/* Canonical snapshot v1: format,version,dialect,queue_pos,uncertain, LE64 epoch,
 * generation,last_operation, LE32 lastSound, LE16 CD, LE32 music timer,
 * replacement start, then 10 fixed 16-byte queue rows. */
size_t audio_logic_snapshot_size(void);
bool audio_logic_snapshot_encode(const AudioLogicState *state,uint8_t *out,size_t size);
#endif
