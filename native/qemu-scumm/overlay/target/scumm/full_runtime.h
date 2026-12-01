/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_FULL_RUNTIME_H
#define FDB_SCUMM_FULL_RUNTIME_H
#include "early.h"
#include "object_logic.h"
#include "object_context.h"
#include "object_visual_intrinsic.h"
#include "transaction.h"
#include "source_view.h"
#include "full_actor.h"
#include "actor_elevation_context.h"
#include "actor_palette.h"
#include "actor_name.h"
#include "actor_animation.h"
#include "actor_costume_live.h"
#include "actor_costume_bridge.h"
#include "actor_geometry_context.h"
#include "actor_costume_visible.h"
#include "actor_visible_pipeline.h"
#include "actor_visible_moving.h"
#include "actor_v0_animate.h"
#include "full_resource_runtime.h"
#include "audio_headless.h"
#include "audio_talk_idle.h"
#include "dialog_context.h"
struct DialogDeclaration;
#include "camera_context.h"
#include "ui_context.h"
#include "room_color_ops.h"
#include "room_same_load.h"
#include "room_continuation.h"
#include "room_start_phase.h"
#include "text_context.h"
#include "verb_authority.h"
#include "verb_complement.h"
#include "v0_bitvars.h"
#include "set_box_flags.h"
struct VerbDeclaration;
/* Versioned logical state. The catalog binds its size and optional variable
 * map; external services and game-specific enhancement hooks remain separate. */
typedef struct ScummFullPending {
 bool active,reply_queued;
 uint64_t id,epoch;
 uint32_t view_id,pc,next_pc,destination,upper_bound,reply,slot;
 uint64_t slot_generation;
 int32_t max_signed;
 ScummInsn decoded;
 uint8_t bytes[SCUMM_INSN_MAX];
} ScummFullPending;
typedef struct ScummFullResource {
 ScummViewResource source;
 uint8_t *staged_bytes; /* transferred into QEMU RAM at admission */
 uint32_t view_id;
 int32_t resource_alias_index;
 bool resident;
} ScummFullResource;
typedef struct ScummFullState {
 int32_t *vars;
 uint32_t variable_count;
 int32_t cutscene_exit_key; /* -1 means unbound */
 int32_t actor_ego_var; /* -1 means fixed injected context */
 ObjectLogicCatalog object_catalog;
 ObjectLogicTables object_tables;
 bool object_table_known; /* Catalog explicitly supplied a complete table, including empty. */
 uint8_t *initial_owner,*initial_state;
 uint64_t service_epoch,next_service_id,clock_epoch,last_clock_id;
 uint32_t view_id, active_slot, active_script;
 uint64_t active_generation;
 uint16_t root_script_id;
 bool scheduler_enabled,start_prepared,lifecycle_prepared,script_running,delay_prepared;
 int32_t prepared_delay;
 uint8_t lifecycle_action;
 int32_t lifecycle_target;
 struct FullResourceAdmission *resource_admission;
 FullResourceRuntime resource_runtime;
 FullResourceEntry *resource_entries,*resource_initial,*resource_shadow,*resource_shadow_initial;
 bool resource_context_enabled,resource_prepared;
 FullResourceVerifyBytes intrinsic_verify;
 bool resource_game_maniac;
 uint8_t resource_status;
 uint64_t resource_epoch;
 FullResourceEvent resource_event;
 int32_t root_resource_alias_index;
 ScummFullResource *resources;
 uint32_t resource_count;
 V0BitsContext *v0_bits_context;
 uint8_t v0_bits_blocked_reason,box_flags_blocked_reason;
 ActorElevationContext *elevation_context;
 struct ActorCostumeContext *costume_context;
 struct ActorPresentationContext *presentation_context;
 struct ActorShowScaleContext *show_scale_context;
 struct ActorV0Context *v0_context;
 struct ObjectContextRuntime *object_context;
 struct AudioCatalogContext *audio_context;
 ScummCameraContext *camera_context;
 RoomOwnedContext *room_owned_context;
 ScummUIContext *ui_context;
 TextPrintContext *text_context;
 struct VerbDeclaration *verb_declaration;
 VerbAuthority *verb_authority;
 VerbComplement *verb_complement;
 ScummVerbProvenance *verb_provenance;
 struct DialogDeclaration *dialog_declaration;
 DialogContext *dialog_context;
 AudioTalkState audio_talk,initial_audio_talk;
 bool audio_talk_enabled;
 uint8_t verb_blocked_reason,room_exec_blocked;
 uint8_t text_blocked_reason,position_blocked_reason,owner_query_blocked_reason,intrinsic_blocked_reason,room_color_blocked_reason,room_load_blocked_reason;
 uint32_t intrinsic_pending_needs;
 bool room_load_target_known;int32_t room_load_target;uint8_t room_stop_preflight;
 RoomContinuation room_continuation;
 uint32_t position_pending_needs;
 ScummRuntime *live_runtime; /* CPU-owned, synchronous dispatch only */
 const ScummViewRegistry *live_view_registry;
 bool (*live_text_digest)(const uint8_t *,size_t,char [65],void *);
 ObjectInventoryRootScopeProof live_root_scope; /* CPU-owned, synchronous dispatch only */
 ScummScheduler *live_scheduler;
 uint64_t last_camera_frame_id;
 uint8_t camera_blocked_reason;
 uint32_t camera_pending_needs;
 int32_t camera_target_room;
 AudioHeadlessAdapter audio_adapter;
 AudioHeadlessNativeConfig audio_native;
 uint64_t next_audio_operation;
 uint8_t audio_blocked_reason,audio_status,audio_gate;
 ActorGeometryContext *geometry_context;
 ActorGeometryVerifyRoom geometry_verify;
 uint8_t costume_status;
 bool actor_enabled;
 uint8_t actor_blocked_reason;
 uint32_t actor_pending_needs;
 uint8_t object_blocked_reason;
 uint32_t object_pending_needs,object_required_hooks;
 FullActor actor;
 uint16_t *actor_palette,*initial_actor_palette;
 size_t actor_palette_count;
 ActorNameEntry *actor_names;
 uint8_t *actor_stand_frames,*actor_redirect_frames;
 uint16_t *actor_walk_scripts;
 ActorNameSource active_name_source;
 TextLogicSource active_text_source;
 char active_code_sha256[65];
 bool (*costume_verify)(const uint8_t *,size_t,const char *);
 bool capture_scene,capture_disasm;
 ScummFullPending pending;
} ScummFullState;
typedef struct VerbEventsBefore { uint64_t retired;ScummRuntime runtime;ScummVerbProvenance provenance;VerbComplement complement; } VerbEventsBefore;
typedef struct ScummFullCapture {
 ScummInsn insn;
 int32_t resolved[SCUMM_ARG_MAX], before, after;
 uint32_t destination;
 uint8_t resolved_count, has_destination, branch_taken, has_object_change,service_phase;
 uint16_t write_count;
 ScummTxnWrite writes[256];
 uint8_t implicit_write_count;
 ScummTxnWrite implicit_writes[SCUMM_TXN_IMPLICIT_MAX];
 bool has_v0_animate_change,v0_resource_loaded;
 ActorV0AnimateResult v0_animate_change;
 uint32_t v0_resource_view;
 uint16_t v0_resource_id;
 char v0_resource_sha256[65];
 bool has_moving_change;
 ActorVisibleMovingResult moving_change;
 uint32_t moving_old_view,moving_new_view;
 uint16_t moving_old_id,moving_new_id;
 bool moving_old_loaded,moving_new_loaded;
 char moving_old_sha256[65],moving_new_sha256[65];
 bool has_show_change;
 ActorVisiblePipelineResult show_change;
 uint32_t show_resource_id;
 uint16_t show_resource_logical_id;
 bool show_resource_loaded;
 char show_resource_sha256[65];
 bool has_visible_change;
 ActorCostumeVisibleResult visible_change;
 bool has_costume_change,costume_before_actor;
 bool costume_resource_loaded;
 uint8_t costume_kind,costume_trace_count;
 uint16_t costume_resource_logical_id;
 ActorCostumeDecodeTrace costume_trace[16];
 bool costume_redraw_before,costume_redraw_after;
 uint16_t costume_actor,costume_before,costume_after;
 uint32_t costume_resource_id;
 char costume_resource_sha256[65];
 ActorCostumeLive costume_state_before,costume_state_after;
 uint16_t costume_palette_before[16],costume_palette_after[16];
 uint64_t service_id,service_epoch;
 int32_t service_max_signed;
 uint32_t service_upper,service_reply;
 ObjectLogicDelta object_change;
 bool has_text_change;
 NarratorPlan *narrator_change;
 TextPrintPlan text_change;
 bool has_inventory_change;
 ObjectInventoryHeadlessStage inventory_change;
 bool has_camera_change,camera_follow;
 uint8_t follow_redraw_changed[256];
 int32_t follow_mouse_before,follow_mouse_after;
 uint64_t follow_ui_generation_before,follow_ui_generation_after;
 ScummCameraResult camera_change;
 bool has_audio_change;
 AudioLogicState audio_before,audio_after;
 AudioLogicResult audio_change;
 bool has_object_context_change;
 ObjectContextChange object_context_change;
 ActorLogicResult actor_change;
 ObjectVisualIntrinsicStage *intrinsic_change;
 bool has_room_color_change;RoomColorPlan room_color_change;
 bool has_room_start_change;RoomStartPlan room_start_change;RoomContinuationIdentity room_start_identity;
 bool has_room_same_load_change;RoomSameLoadPlan room_same_load_change;
 bool has_box_flags_change;uint64_t box_flags_before_retired;BoxFlagsPlan box_flags_change;
 bool has_v0_bits_change;uint64_t v0_bits_before_retired;V0BitsPlan v0_bits_change;
 bool has_verb_change,verb_observer_exhausted;VerbComplementPlan verb_change;VerbEventsBefore *verb_before;
 bool has_actor_change,has_palette_change,has_name_change,has_elevation_change;
 uint16_t elevation_actor;ActorQueryResult elevation_change;
 uint16_t name_actor;
 ActorNameEntry name_before,name_after;
 ActorPaletteResult palette_change;
} ScummFullCapture;
bool scumm_full_object_access(uint16_t handler_id,bool *write);
const char *scumm_full_execution_support(unsigned version,const ScummInsn *insn,bool scheduler,bool actor_enabled,bool resource_context);
/* Construct transient camera inputs from the authoritative live state. The
 * caller owns actors[256]; no pointers escape this synchronous dispatch. */
bool scumm_full_camera_environment(ScummFullState *, unsigned version,
 unsigned dialect, bool require_room, ScummCameraEnvironment *, ScummCameraActor actors[256]);
const char *scumm_full_execution_support_profile(unsigned version,unsigned dialect,const ScummInsn *insn,bool scheduler,bool actor_enabled,bool resource_context,bool object_context,bool audio_context,bool camera_context,bool room_context,bool verb_context,bool bitvars_context,bool geometry_context);
bool scumm_full_is_text_handler(uint16_t handler);
bool scumm_full_is_inventory_handler(uint16_t handler);
bool scumm_full_is_camera_handler(const ScummInsn *insn);
bool scumm_full_is_audio_handler(uint16_t handler);
bool scumm_full_resolve(unsigned version,const ScummFullState *state,const ScummArg *arg,int32_t *value);
bool scumm_full_resource_handler(unsigned version, uint16_t handler);
bool scumm_full_resource_static_noop(const ScummInsn *insn);
bool scumm_full_is_object_write(uint16_t handler_id);
bool scumm_full_is_service_handler(uint16_t handler_id);
bool scumm_full_decode(unsigned version,unsigned dialect,const uint8_t *code,size_t len,
                       uint32_t pc,const ScummFullState *full,ScummInsn *insn);
bool scumm_full_execute(unsigned version,unsigned dialect,const uint8_t *code,size_t len,
                        ScummState *cpu,ScummFullState *full,ScummFullCapture *capture);
#endif
