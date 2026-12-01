/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_EXEC_VIEW_H
#define FDISBULL_ROOM_EXEC_VIEW_H
#include "source_view.h"
#include "full_resource_runtime.h"
#include "scheduler.h"
typedef enum {ROOM_EXEC_VIEW_READY,ROOM_EXEC_VIEW_ABSENT,ROOM_EXEC_VIEW_MISSING,ROOM_EXEC_VIEW_MALFORMED,ROOM_EXEC_VIEW_STALE,ROOM_EXEC_VIEW_CAPACITY} RoomExecViewStatus;
typedef enum {ROOM_EXEC_EXIT=10001,ROOM_EXEC_ENTRY=10002} RoomExecKind;
typedef bool (*RoomExecMappingVerify)(const ScummViewResource *,void *);
/* No registry or scheduler mutation. mapped must be a machine-owned read-only
 * mapping of the exact actual room resource; callback checks that authority. */
RoomExecViewStatus room_exec_view_plan(const FullResourceEntry *,const ScummViewResource *,RoomExecKind,FullResourceDigestBytes,RoomExecMappingVerify,void *,ScummCodeView *);
typedef struct {ScummViewResource source;uint32_t catalog_index,exit_view,entry_view;RoomExecViewStatus exit_status,entry_status;} ScummRoomExecutable;
typedef struct {uint32_t view_id,catalog_index;uint64_t starts,resource_epoch;FullResourceIdentity resource_identity;} RoomSlotView;
bool room_slot_view_bind(RoomSlotView *,size_t,const ScummScheduler *,const ScummViewRegistry *,const FullResourceRuntime *,unsigned slot,uint32_t view_id,uint32_t catalog_index);
uint32_t room_slot_view_get(const RoomSlotView *,size_t,const ScummScheduler *,const ScummViewRegistry *,const FullResourceRuntime *,unsigned slot);
#endif
