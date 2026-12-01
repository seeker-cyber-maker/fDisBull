/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_exec_view.h"
#include <string.h>
static uint16_t word(const uint8_t *p){return (uint16_t)(p[0]|((uint16_t)p[1]<<8));}
static void hex(const uint8_t *in,char out[65]){static const char h[]="0123456789abcdef";for(unsigned i=0;i<32;i++){out[2*i]=h[in[i]>>4];out[2*i+1]=h[in[i]&15];}out[64]=0;}
RoomExecViewStatus room_exec_view_plan(const FullResourceEntry *e,const ScummViewResource *mapped,RoomExecKind kind,FullResourceDigestBytes digest,RoomExecMappingVerify verify,void *opaque,ScummCodeView *out){
 if(!e||!mapped||!digest||!verify||!out||(kind!=ROOM_EXEC_EXIT&&kind!=ROOM_EXEC_ENTRY))return ROOM_EXEC_VIEW_MALFORMED;
 if(e->kind!=FULL_RESOURCE_ROOM||e->id<=0||e->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!e->bytes||!e->size)return ROOM_EXEC_VIEW_MISSING;
 if(mapped->kind!=FULL_RESOURCE_SCUMM_ROOM||mapped->id!=(uint32_t)e->id||mapped->version!=2||mapped->dialect!=0||mapped->size!=e->size||!mapped->bytes||!verify(mapped,opaque))return ROOM_EXEC_VIEW_STALE;
 char expected[65],actual[65];hex(e->identity.sha256,expected);
 if(memcmp(expected,mapped->sha256,65)||!digest(e->bytes,e->size,actual,opaque)||memcmp(expected,actual,65)||memcmp(mapped->bytes,e->bytes,e->size))return ROOM_EXEC_VIEW_STALE;
 const uint8_t *p=e->bytes;uint32_t size=e->size;if(size<28||size>65535||word(p)!=size)return ROOM_EXEC_VIEW_MALFORMED;
 uint32_t exit=word(p+24),entry=word(p+26);if((exit&&(exit<28||exit>=size))||(entry&&(entry<28||entry>=size)))return ROOM_EXEC_VIEW_MALFORMED;
 uint32_t offset=kind==ROOM_EXEC_EXIT?exit:entry;if(!offset)return ROOM_EXEC_VIEW_ABSENT;uint32_t end=size;if(end<=offset)return ROOM_EXEC_VIEW_MALFORMED;
 ScummCodeView v={.resource=mapped,.body_offset=offset,.body_size=end-offset,.entry_pc=0,.entry_id=(uint32_t)kind,.source_kind=2};
 if(!digest(p+offset,v.body_size,v.body_sha256,opaque))return ROOM_EXEC_VIEW_STALE;*out=v;return ROOM_EXEC_VIEW_READY;
}
bool room_slot_view_bind(RoomSlotView *bindings,size_t count,const ScummScheduler *sched,const ScummViewRegistry *registry,const FullResourceRuntime *runtime,unsigned slot,uint32_t id,uint32_t index){
 if(!bindings||!sched||!registry||!runtime||!runtime->initialized||runtime->version!=2||runtime->dialect!=0||runtime->reset_epoch!=runtime->catalog.reset_epoch||!runtime->catalog.entries||index>=runtime->catalog.entry_count||slot>=count||slot>=sched->slot_capacity||slot>=SCUMM_SCHED_MAX_SLOTS)return false;
 const ScummSchedSlot *s=&sched->slots[slot];const ScummCodeView *v=scumm_view_get(registry,id);const FullResourceEntry *e=&runtime->catalog.entries[index];char expected[65];hex(e->identity.sha256,expected);
 if(!v||!v->resource||!v->resource->bytes||v->resource->version!=2||v->resource->dialect!=0||s->status!=SCUMM_SLOT_RUNNABLE||s->scope!=SCUMM_SCOPE_ROOM||!s->starts||s->script_id!=v->entry_id||s->room_id!=v->resource->id||v->resource->kind!=FULL_RESOURCE_SCUMM_ROOM||v->source_kind!=2||(v->entry_id!=ROOM_EXEC_EXIT&&v->entry_id!=ROOM_EXEC_ENTRY)||
    e->kind!=FULL_RESOURCE_ROOM||e->id!=(int32_t)v->resource->id||e->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!e->resident||!e->bytes||e->size!=v->resource->size||memcmp(expected,v->resource->sha256,65)||memcmp(e->bytes,v->resource->bytes,e->size))return false;
 bindings[slot]=(RoomSlotView){.view_id=id,.catalog_index=index,.starts=s->starts,.resource_epoch=runtime->reset_epoch,.resource_identity=e->identity};return true;
}
uint32_t room_slot_view_get(const RoomSlotView *b,size_t count,const ScummScheduler *s,const ScummViewRegistry *r,const FullResourceRuntime *runtime,unsigned slot){
 if(!b||!s||!runtime||slot>=count||slot>=s->slot_capacity||slot>=SCUMM_SCHED_MAX_SLOTS||!b[slot].view_id||b[slot].starts!=s->slots[slot].starts||b[slot].resource_epoch!=runtime->reset_epoch||!runtime->catalog.entries||b[slot].catalog_index>=runtime->catalog.entry_count)return 0;
 const FullResourceIdentity *actual=&runtime->catalog.entries[b[slot].catalog_index].identity,*expected=&b[slot].resource_identity;
 if(actual->view_id!=expected->view_id||actual->generation!=expected->generation||memcmp(actual->sha256,expected->sha256,sizeof actual->sha256))return 0;
 RoomSlotView copy[SCUMM_SCHED_MAX_SLOTS]={0};return room_slot_view_bind(copy,SCUMM_SCHED_MAX_SLOTS,s,r,runtime,slot,b[slot].view_id,b[slot].catalog_index)?b[slot].view_id:0;
}
