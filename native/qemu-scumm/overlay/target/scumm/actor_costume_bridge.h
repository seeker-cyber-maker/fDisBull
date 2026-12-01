/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_COSTUME_BRIDGE_H
#define FDISBULL_ACTOR_COSTUME_BRIDGE_H
#include "actor_costume_live.h"
#include "actor_costume_decode.h"
#include "full_resource_logic.h"
typedef enum ActorCostumeBridgeStatus { ACB_CHANGED,ACB_UNCHANGED,ACB_INVALID,
 ACB_NEED_CONTEXT,ACB_NEED_RESOURCE,ACB_NEED_RESIDENCY,ACB_NEED_VISIBLE,
 ACB_NEED_FRAME,ACB_BAD_RESOURCE,ACB_CAPACITY } ActorCostumeBridgeStatus;
typedef struct ActorCostumeDecodeTrace {
 uint32_t frame;uint16_t channel_mask;ActorCostumeLive before,after;
} ActorCostumeDecodeTrace;
typedef struct ActorCostumeBridgeResult {
 ActorCostumeBridgeStatus status;ActorCostumeDecodeRequest request;
 ActorCostumeLive before,after;uint16_t costume_before,costume_after;
 uint16_t facing_before,facing_after;
 bool redraw_before,redraw_after;uint16_t channel_mask;
 bool resource_used,ordered_history_unavailable;
 uint8_t trace_count;ActorCostumeDecodeTrace trace[16];
} ActorCostumeBridgeResult;
/* CPU validates the instruction and source/slot generation against its view
 * registry before calling. The bridge checks current actor, epoch, explicit
 * resource generation and real SHA callback; it stages all changes locally. */
ActorCostumeBridgeResult actor_costume_start(ActorLogicState *actors,ActorCostumeContext *costumes,
 const ActorCostumeDecodeRequest *request,const FullResourceEntry *resource,ActorCostumeHashVerifier verify,
 bool capture_history,bool frame_resolved);
/* V1/V2 setDirection: repeated source decode from staged limb frames, always
 * with full 0xffff mask. CPU supplies the already normalized direction in
 * request.facing and validates the decoded calling instruction/source. */
ActorCostumeBridgeResult actor_costume_direction(ActorLogicState *actors,ActorCostumeContext *costumes,
 const ActorCostumeDecodeRequest *request,const FullResourceEntry *resource,ActorCostumeHashVerifier verify,
 bool capture_history);
/* Invisible classic old-bundle set-costume, atomic across actor/costume/palette.
 * Caller checks snapshot-v2 capability and decoded source before invoking. */
ActorCostumeBridgeResult actor_costume_assign(ActorLogicState *actors,ActorCostumeContext *costumes,
 unsigned version,int32_t actor_id,int32_t value,uint64_t epoch,uint64_t actor_generation,
 uint16_t *palette,size_t palette_values);
#endif
