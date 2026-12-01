/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_CAMERA_LOGIC_H
#define FDISBULL_SCUMM_CAMERA_LOGIC_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum ScummCameraMode {
    SCUMM_CAMERA_UNSET=0, SCUMM_CAMERA_NORMAL=1,
    SCUMM_CAMERA_FOLLOW=2, SCUMM_CAMERA_PAN=3
} ScummCameraMode;
typedef enum ScummCameraOp {
    SCUMM_CAMERA_PAN_TO, SCUMM_CAMERA_SET_AT, SCUMM_CAMERA_FOLLOW_ACTOR,
    SCUMM_CAMERA_SET_SCROLL_LIMITS, SCUMM_CAMERA_FRAME_VAR_SYNC,
    SCUMM_CAMERA_FRAME_TICK
} ScummCameraOp;
typedef enum ScummCameraStatus {
    SCUMM_CAMERA_PLAN_READY, SCUMM_CAMERA_NEEDS_CONTEXT,
    SCUMM_CAMERA_NEEDS_ROOM_TRANSITION, SCUMM_CAMERA_INVALID
} ScummCameraStatus;
enum ScummCameraNeed {
    SCUMM_CAMERA_NEED_PROFILE=1u<<0, SCUMM_CAMERA_NEED_ACTOR=1u<<1,
    SCUMM_CAMERA_NEED_ROOM=1u<<2, SCUMM_CAMERA_NEED_TRIGGERS=1u<<3,
    SCUMM_CAMERA_NEED_BOUNDS=1u<<4, SCUMM_CAMERA_NEED_FAST_FLAG=1u<<5,
    SCUMM_CAMERA_NEED_SCROLL_SCRIPT=1u<<6, SCUMM_CAMERA_NEED_CAMERA_POS_VAR=1u<<7,
    SCUMM_CAMERA_NEED_STRIP_COUNT=1u<<8
};
typedef struct ScummCameraState {
    int32_t current_x, destination_x, screen_start_strip;
    int32_t left_trigger, right_trigger;
    uint8_t mode, follow_actor, moving_to_actor;
    uint64_t generation;
} ScummCameraState;
typedef struct ScummCameraActor {
    bool known, valid;
    uint8_t id, room;
    int16_t real_x; /* Actor::getRealPos().x; v0-v2 getPos().x is real_x * 8. */
} ScummCameraActor;
typedef struct ScummCameraEnvironment {
    unsigned version, dialect;
    bool current_room_known;
    uint8_t current_room;
    bool state_context_known, trigger_context_known, screen_start_strip_known;
    int32_t screen_width, room_width, strip_count;
    bool strip_count_known;
    bool min_x_binding, min_x_known;
    int32_t min_x;
    bool max_x_binding, max_x_known;
    int32_t max_x;
    bool snap_scroll;
    bool fast_x_binding, fast_x_known;
    int32_t fast_x_value;
    bool scroll_script_binding, scroll_script_value_known;
    int32_t scroll_script_id;
    bool camera_pos_binding;
    int32_t camera_pos_variable;
    bool camera_min_var_binding, camera_max_var_binding;
    int32_t camera_min_variable, camera_max_variable;
    bool variable_count_known;
    uint32_t variable_count;
    bool actor_table_known;
    size_t actor_count;
    const ScummCameraActor *actors;
} ScummCameraEnvironment;
typedef struct ScummCameraEffects {
    uint32_t scroll_script_calls;
    int32_t scroll_script_id;
    bool write_camera_pos;
    int32_t camera_pos_variable, camera_pos_value;
    bool write_camera_min_x, write_camera_max_x;
    int32_t camera_min_variable, camera_min_value;
    int32_t camera_max_variable, camera_max_value;
    uint32_t inventory_script_ex_calls;
    bool actors_need_redraw;
    uint32_t viewport_refresh_calls;
    bool scroll_script_call_due;
    bool logical_x_moved;
} ScummCameraEffects;
typedef struct ScummCameraDelta {uint8_t field; int32_t before,after;} ScummCameraDelta;
typedef struct ScummCameraResult {
    ScummCameraStatus status;
    uint32_t needs;
    int32_t target_room;
    ScummCameraState before, after;
    ScummCameraEffects effects;
    bool logical_mutation; uint8_t delta_count; ScummCameraDelta deltas[16];
} ScummCameraResult;

/* Pure v0-v2 logical camera transition. Operands are already resolved using
 * the source decoder's direct/variable rule; no bytecode is consumed here.
 * PLAN_READY describes a deterministic plan only: caller must execute the
 * typed script/inventory/render effects before retiring the source instruction. */
ScummCameraStatus scumm_camera_plan(const ScummCameraState *state,
    const ScummCameraEnvironment *environment, ScummCameraOp operation,
    int32_t resolved_value, ScummCameraResult *result);
/* v0-v2 SO_ROOM_SCROLL (roomOps selector 1) consumes two resolved byte/var
 * values, scales each by eight, clamps to viewport/room, and writes the two
 * mapped camera bound variables. */
ScummCameraStatus scumm_camera_plan_capture(const ScummCameraState *state,
    const ScummCameraEnvironment *environment, ScummCameraOp operation,
    int32_t resolved_value, bool capture, ScummCameraResult *result);
ScummCameraStatus scumm_camera_plan_scroll_limits(const ScummCameraState *state,
    const ScummCameraEnvironment *environment, int32_t resolved_min,
    int32_t resolved_max, ScummCameraResult *result);
#endif
