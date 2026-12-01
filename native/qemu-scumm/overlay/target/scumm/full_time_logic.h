/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FULL_TIME_LOGIC_H
#define FULL_TIME_LOGIC_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

typedef enum FullTimeStatus {
    FULL_TIME_RUNNING = 0,
    FULL_TIME_PAUSED = 1,
    FULL_TIME_FROZEN = 2,
    FULL_TIME_DEAD = 3
} FullTimeStatus;

typedef enum FullTimeCode {
    FULL_TIME_OK = 0,
    FULL_TIME_BAD_ARGUMENT,
    FULL_TIME_BAD_PROFILE,
    FULL_TIME_BAD_ENCODING,
    FULL_TIME_BAD_STATUS,
    FULL_TIME_STALE_SLOT,
    FULL_TIME_OVERFLOW
} FullTimeCode;

typedef enum FullTimeEncoding {
    FULL_TIME_DELAY_COMPLEMENT24 = 0,
    FULL_TIME_DELAY_VARIABLE = 1
} FullTimeEncoding;

typedef struct FullTimeIdentity {
    uint32_t source_id;
    uint32_t view_id;
    uint64_t slot_generation;
} FullTimeIdentity;

typedef struct FullTimeState {
    uint8_t version;
    uint8_t dialect;
    FullTimeStatus status;
    int32_t delay;
    FullTimeIdentity identity;
} FullTimeState;

typedef struct FullTimeRequest {
    uint8_t version;
    uint8_t dialect;
    FullTimeEncoding encoding;
    uint32_t raw24;
    int32_t resolved_value;
    int32_t elapsed_amount;
    FullTimeIdentity identity;
} FullTimeRequest;

typedef struct FullTimeDelta {
    FullTimeStatus status_before;
    FullTimeStatus status_after;
    int32_t delay_before;
    int32_t delay_after;
    uint8_t status_changed;
    uint8_t delay_changed;
    uint8_t resume_eligible;
    FullTimeIdentity identity;
} FullTimeDelta;

typedef struct FullTimeResult {
    FullTimeCode code;
    FullTimeDelta delta;
} FullTimeResult;

/* Initializes an explicit slot snapshot. Identity is retained across events. */
FullTimeCode full_time_state_init(FullTimeState *state, uint8_t version,
                                  uint8_t dialect, FullTimeStatus status,
                                  int32_t delay, FullTimeIdentity identity);

/* Applies an o2_delay-style encoded operand or resolved o5_delayVariable value.
 * Delay opcodes pause even when the resulting delay is zero. */
FullTimeResult full_time_set_delay(FullTimeState *state,
                                   const FullTimeRequest *request);

/* Applies one explicit interpreter countdown decrement. elapsed_amount is in
 * the same countdown units supplied by the caller; no wall clock is read.
 * Only paused slots decrement and wake strictly below zero. */
FullTimeResult full_time_decrease_delay(FullTimeState *state,
                                        const FullTimeRequest *request);

#ifdef __cplusplus
}
#endif
#endif
