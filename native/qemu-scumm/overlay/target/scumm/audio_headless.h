/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_AUDIO_HEADLESS_H
#define FDISBULL_SCUMM_AUDIO_HEADLESS_H

#include "audio_logic.h"
#include "full_resource_runtime.h"

/* These values are populated from the live native sound module configuration,
 * never from a guest or a serialized caller response. The adapter accepts only
 * known-absent backends. */
typedef enum AudioHeadlessBackendMode {
    AUDIO_HEADLESS_BACKEND_UNKNOWN=0,
    AUDIO_HEADLESS_BACKEND_ABSENT=1,
    AUDIO_HEADLESS_BACKEND_PRESENT_IDLE=2,
    AUDIO_HEADLESS_BACKEND_PRESENT_ACTIVE=3
} AudioHeadlessBackendMode;

typedef struct AudioHeadlessNativeConfig {
    const void *module_identity;
    uint64_t config_generation;
    uint8_t config_known, midi_queue_known, midi_queue_empty;
    AudioHeadlessBackendMode cd, mixer, midi, music_engine;
} AudioHeadlessNativeConfig;

typedef enum AudioHeadlessGate {
    AUDIO_HEADLESS_READY=0,
    AUDIO_HEADLESS_BAD_PROFILE,
    AUDIO_HEADLESS_BAD_STATE,
    AUDIO_HEADLESS_BAD_RESOURCE_CONTEXT,
    AUDIO_HEADLESS_STALE_BINDING
} AudioHeadlessGate;

typedef struct AudioHeadlessAdapter {
    AudioLogicState *audio;
    const AudioLogicState *initial_audio;
    FullResourceRuntime *resources;
    int32_t *variables;
    size_t variable_count;
    const void *module_identity;
    uint64_t config_generation, bound_audio_generation, reset_epoch;
    char catalog_sha256[65];
    uint8_t initialized;
} AudioHeadlessAdapter;

/* Bind only a complete, live native configuration snapshot with all four
 * device families absent. Current CD/timer state must also be quiescent. */
AudioHeadlessGate audio_headless_bind(AudioHeadlessAdapter *adapter,
    const AudioHeadlessNativeConfig *native, AudioLogicState *audio,
    const AudioLogicState *initial_audio, const char catalog_sha256[65],
    FullResourceRuntime *resources, int32_t *variables, size_t variable_count);

/* Execute source queue semantics and the exact absent-device no-op. Device
 * changes are never simulated; only ScummVM's local queue fields are changed. */
AudioHeadlessGate audio_headless_apply(AudioHeadlessAdapter *adapter,
    const AudioHeadlessNativeConfig *native, const AudioLogicRequest *request,
    AudioLogicResult *result);

/* Derive the running result from this bound no-device config, the real queue,
 * and the canonical resource runtime, in ScummVM's query precedence order. */
AudioHeadlessGate audio_headless_query(AudioHeadlessAdapter *adapter,
    const AudioHeadlessNativeConfig *native, const AudioLogicRequest *request,
    AudioLogicResult *result);

/* Reset must follow the coordinated resource reset and use its exact epoch. */
AudioHeadlessGate audio_headless_reset(AudioHeadlessAdapter *adapter,
    const AudioHeadlessNativeConfig *native, uint64_t new_epoch);

#endif
