/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_time_logic.h"
#include <limits.h>
#include <stddef.h>
#include <string.h>

static int valid_status(FullTimeStatus s) {
    return s >= FULL_TIME_RUNNING && s <= FULL_TIME_DEAD;
}
static int same_identity(FullTimeIdentity a, FullTimeIdentity b) {
    return a.source_id == b.source_id && a.view_id == b.view_id &&
           a.slot_generation == b.slot_generation;
}
static int valid_profile(unsigned version, unsigned dialect) {
    return version <= 2 && dialect <= 2;
}
static FullTimeResult result_for(const FullTimeState *s, FullTimeCode code,
                                 FullTimeStatus before_status, int32_t before_delay) {
    FullTimeResult r;
    memset(&r, 0, sizeof(r));
    r.code = code;
    r.delta.status_before = before_status;
    r.delta.status_after = s->status;
    r.delta.delay_before = before_delay;
    r.delta.delay_after = s->delay;
    r.delta.status_changed = (uint8_t)(before_status != s->status);
    r.delta.delay_changed = (uint8_t)(before_delay != s->delay);
    r.delta.resume_eligible = (uint8_t)(s->status == FULL_TIME_RUNNING);
    r.delta.identity = s->identity;
    return r;
}
static FullTimeResult reject(const FullTimeState *s, FullTimeCode code) {
    FullTimeStatus st = s ? s->status : FULL_TIME_DEAD;
    int32_t d = s ? s->delay : 0;
    if (!s) {
        FullTimeResult r;
        memset(&r, 0, sizeof(r));
        r.code = code;
        return r;
    }
    return result_for(s, code, st, d);
}
static FullTimeCode validate_state(const FullTimeState *s) {
    if (!s) return FULL_TIME_BAD_ARGUMENT;
    if (!valid_profile(s->version, s->dialect)) return FULL_TIME_BAD_PROFILE;
    if (!valid_status(s->status)) return FULL_TIME_BAD_STATUS;
    return FULL_TIME_OK;
}
static FullTimeCode validate_request(const FullTimeState *s,
                                     const FullTimeRequest *q) {
    FullTimeCode c = validate_state(s);
    if (c != FULL_TIME_OK) return c;
    if (!q) return FULL_TIME_BAD_ARGUMENT;
    if (!valid_profile(q->version, q->dialect) ||
        q->version != s->version || q->dialect != s->dialect)
        return FULL_TIME_BAD_PROFILE;
    if (!same_identity(q->identity, s->identity)) return FULL_TIME_STALE_SLOT;
    return FULL_TIME_OK;
}
FullTimeCode full_time_state_init(FullTimeState *s, uint8_t version,
                                  uint8_t dialect, FullTimeStatus status,
                                  int32_t delay, FullTimeIdentity identity) {
    if (!s) return FULL_TIME_BAD_ARGUMENT;
    if (!valid_profile(version, dialect)) return FULL_TIME_BAD_PROFILE;
    if (!valid_status(status)) return FULL_TIME_BAD_STATUS;
    s->version = version;
    s->dialect = dialect;
    s->status = status;
    s->delay = delay;
    s->identity = identity;
    return FULL_TIME_OK;
}
FullTimeResult full_time_set_delay(FullTimeState *s,
                                   const FullTimeRequest *q) {
    FullTimeCode c = validate_request(s, q);
    if (c != FULL_TIME_OK) return reject(s, c);
    if (s->status != FULL_TIME_RUNNING) return reject(s, FULL_TIME_BAD_STATUS);
    int32_t next;
    if (q->encoding == FULL_TIME_DELAY_COMPLEMENT24) {
        if (q->raw24 > 0xFFFFFFu) return reject(s, FULL_TIME_BAD_ENCODING);
        next = (int32_t)(0xFFFFFFu - q->raw24);
    } else if (q->encoding == FULL_TIME_DELAY_VARIABLE) {
        if (s->version == 0) return reject(s, FULL_TIME_BAD_ENCODING);
        next = q->resolved_value;
    } else {
        return reject(s, FULL_TIME_BAD_ENCODING);
    }
    FullTimeStatus old_status = s->status;
    int32_t old_delay = s->delay;
    s->delay = next;
    s->status = FULL_TIME_PAUSED;
    return result_for(s, FULL_TIME_OK, old_status, old_delay);
}
FullTimeResult full_time_decrease_delay(FullTimeState *s,
                                        const FullTimeRequest *q) {
    FullTimeCode c = validate_request(s, q);
    if (c != FULL_TIME_OK) return reject(s, c);
    if (q->elapsed_amount < 0) return reject(s, FULL_TIME_BAD_ARGUMENT);
    FullTimeStatus old_status = s->status;
    int32_t old_delay = s->delay;
    if (s->status != FULL_TIME_PAUSED)
        return result_for(s, FULL_TIME_OK, old_status, old_delay);
    int64_t next = (int64_t)s->delay - (int64_t)q->elapsed_amount;
    if (next < INT32_MIN || next > INT32_MAX)
        return reject(s, FULL_TIME_OVERFLOW);
    if (next < 0) {
        s->delay = 0;
        s->status = FULL_TIME_RUNNING;
    } else {
        s->delay = (int32_t)next;
    }
    return result_for(s, FULL_TIME_OK, old_status, old_delay);
}
