/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_exec_view.h"
#include <assert.h>
#include <string.h>
#include <glib.h>
static bool digest(const uint8_t *p,size_t n,char out[65],void *opaque){(void)opaque;char *value=g_compute_checksum_for_data(G_CHECKSUM_SHA256,p,n);if(!value)return false;memcpy(out,value,65);g_free(value);return true;}
static void identity(FullResourceEntry *e,ScummViewResource *r){GChecksum *c=g_checksum_new(G_CHECKSUM_SHA256);g_checksum_update(c,e->bytes,e->size);gsize n=32;g_checksum_get_digest(c,e->identity.sha256,&n);memcpy(r->sha256,g_checksum_get_string(c),65);g_checksum_free(c);}
static bool mapped(const ScummViewResource *r,void *opaque){return r==opaque;}
int main(void){
 uint8_t raw[32]={32,0},ram[32];raw[24]=28;raw[26]=30;raw[28]=1;raw[29]=2;raw[30]=3;raw[31]=4;memcpy(ram,raw,32);
 FullResourceEntry e={.kind=FULL_RESOURCE_ROOM,.id=45,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.bytes=raw,.size=32};
 ScummViewResource r={.bytes=ram,.size=32,.id=45,.kind=FULL_RESOURCE_SCUMM_ROOM,.version=2,.guest_base=65536};identity(&e,&r);
 ScummCodeView v;memset(&v,0x5a,sizeof v);ScummCodeView sentinel=v;
 assert(room_exec_view_plan(&e,&r,ROOM_EXEC_ENTRY,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_READY&&v.body_offset==30&&v.body_size==2&&v.entry_id==10002);
 ScummCodeView entries[2];ScummViewRegistry registry={.views=entries,.capacity=2};uint32_t id;assert(scumm_view_intern(&registry,&v,&id));
 ScummScheduler scheduler={.slot_capacity=3};scheduler.slots[2]=(ScummSchedSlot){.status=SCUMM_SLOT_RUNNABLE,.scope=SCUMM_SCOPE_ROOM,.script_id=10002,.room_id=45,.starts=2};RoomSlotView bindings[3]={0};e.resident=1;e.identity.view_id=99;e.identity.generation=7;FullResourceRuntime runtime={.initialized=true,.version=2,.reset_epoch=4};runtime.catalog.entries=&e;runtime.catalog.entry_count=1;runtime.catalog.reset_epoch=4;
 assert(room_slot_view_bind(bindings,3,&scheduler,&registry,&runtime,2,id,0));assert(room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2)==id);
 memset(r.sha256,'x',65);assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));identity(&e,&r);
 r.bytes=NULL;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));r.bytes=ram;
 e.resident=0;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));e.resident=1;e.identity.generation++;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));e.identity.generation--;runtime.reset_epoch++;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));runtime.reset_epoch--;
 scheduler.slots[2].starts++;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));scheduler.slots[2].starts--;scheduler.slots[2].room_id++;assert(!room_slot_view_get(bindings,3,&scheduler,&registry,&runtime,2));scheduler.slots[2].room_id--;
 assert(room_exec_view_plan(&e,&r,ROOM_EXEC_EXIT,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_READY&&v.body_offset==28&&v.body_size==4&&v.entry_id==10001);
 v=sentinel;ram[31]++;assert(room_exec_view_plan(&e,&r,ROOM_EXEC_ENTRY,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_STALE&&!memcmp(&v,&sentinel,sizeof v));ram[31]--;
 raw[26]=0;memcpy(ram,raw,32);identity(&e,&r);assert(room_exec_view_plan(&e,&r,ROOM_EXEC_ENTRY,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_ABSENT&&!memcmp(&v,&sentinel,sizeof v));
 assert(room_exec_view_plan(&e,&r,ROOM_EXEC_EXIT,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_READY&&v.body_offset==28);v=sentinel;
 raw[24]=0;memcpy(ram,raw,32);identity(&e,&r);assert(room_exec_view_plan(&e,&r,ROOM_EXEC_ENTRY,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_ABSENT&&!memcmp(&v,&sentinel,sizeof v));
 e.id=0;assert(room_exec_view_plan(&e,&r,ROOM_EXEC_EXIT,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_MISSING);e.id=45;
 e.backing=FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE;assert(room_exec_view_plan(&e,&r,ROOM_EXEC_ENTRY,digest,mapped,&r,&v)==ROOM_EXEC_VIEW_MISSING&&!memcmp(&v,&sentinel,sizeof v));return 0;
}
