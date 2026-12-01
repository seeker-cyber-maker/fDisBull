/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_visual_intrinsic_events.h"
#include <assert.h>
#include <string.h>
int main(void){
 char hash[65],raw[65];memset(hash,'a',64);hash[64]=0;memset(raw,'b',64);raw[64]=0;
 uint8_t before[]={0,1,0,0},after[]={0,1,1,0},bytes[14]={0},state[]={0,8};bytes[7]=1;bytes[9]=2;
 ObjectContextEntry e={0};e.copy_kind=OBJECT_CONTEXT_LOCAL;e.object.id=1;e.object.local_slot=1;e.source_local_slot=1;e.source_size=14;e.source_view_id=536870913;e.bytes=bytes;memcpy(e.source_sha256,raw,65);
 ObjectContextRuntime ctx={.rows=&e,.row_count=1,.epoch=2,.mutation_generation=6};ScummUIContext u={0};u.ui=(ObjectInventoryHeadlessUI){.epoch=3,.generation=8,.strip_count=4,.screen_start_strip=0,.screen_end_strip=3,.dirty_strips=after,.object_redraw_count=0,.object_strip_redraw_count=1,.background_needs_redraw=1};
 ObjectVisualIntrinsicStage s={.status=OBJECT_VISUAL_INTRINSIC_READY,.applied=1,.object_id=1,.table_index=1,.state_delta={.logical_id=1,.table_index=1,.before=0,.after=8,.field=OBJECT_LOGIC_STATE},.state_would_change=1,.matched_local_row=1,.local_row_index=0,.local_slot=1,.source_size=14,.source_local_slot=1,.source_view_id=536870913,.object_epoch=2,.object_mutation_generation=5,.ui_epoch=3,.ui_generation=7,.ui_strip_count=4,.state_table_ptr=state,.object_table_count=2,.source_bytes_before=bytes,.dirty_strips_before=before,.dirty_strips_after=after,.object_context_ptr=&ctx,.ui_context_ptr=&u};memcpy(s.source_sha256,raw,65);
 memcpy(ctx.catalog_sha256,hash,65);memcpy(u.catalog_sha256,hash,65);memcpy(s.callsite.catalog_sha256,hash,65);s.callsite.resolved_id=1;
 s.dirty_delta=(ObjectVisualDirtyDelta){.epoch=3,.generation=7,.strip_count=4,.screen_start_strip=0,.screen_end_strip=3,.object_redraw_before=UINT32_MAX,.object_redraw_after=0,.object_strip_redraw_before=UINT32_MAX,.object_strip_redraw_after=1,.object_draw_queue_before=3,.object_draw_queue_after=0,.background_before=0,.background_after=1,.matched=1,.geometry_x_strip=1,.geometry_width_strips=2};
 ScummTxnIdentity id={0};ScummChange values[20];ScummTxnBatch b;assert(scumm_txn_begin(&b,SCUMM_OBS_SCENE,&id,values,20));assert(object_visual_intrinsic_events(&b,&s,hash));unsigned fields[]={2,5,6,6,7,8,9,4,21};assert(b.count==9);for(unsigned i=0;i<9;i++)assert(values[i].field==fields[i]);assert(values[1].source_id==0&&!values[1].has_object_target&&values[2].source_id==536870913&&values[4].subject==2&&values[2].before==UINT32_MAX&&values[2].after==0);
 size_t n=b.count,total=b.total;u.ui.background_needs_redraw=0;assert(!object_visual_intrinsic_events(&b,&s,hash)&&b.count==n&&b.total==total);u.ui.background_needs_redraw=1;
 e.source_offset=1;assert(!object_visual_intrinsic_events(&b,&s,hash)&&b.count==n&&b.total==total);e.source_offset=0;
 ScummTxnBatch off;assert(scumm_txn_begin(&off,0,&id,NULL,0));assert(object_visual_intrinsic_events(&off,&s,hash)&&off.count==0&&off.total==0);
 ScummTxnBatch limited;ScummChange one[1];assert(scumm_txn_begin(&limited,SCUMM_OBS_SCENE,&id,one,1));assert(object_visual_intrinsic_events(&limited,&s,hash)&&limited.count==1&&limited.total==9);
 s.matched_local_row=0;s.dirty_delta.matched=0;s.dirty_delta.object_strip_redraw_after=s.dirty_delta.object_strip_redraw_before;s.dirty_delta.background_before=s.dirty_delta.background_after=1;u.ui.object_strip_redraw_count=UINT32_MAX;memcpy(after,before,4);ScummTxnBatch missing;assert(scumm_txn_begin(&missing,SCUMM_OBS_SCENE,&id,values,20));assert(object_visual_intrinsic_events(&missing,&s,hash));assert(values[1].field==5&&!values[1].has_object_target&&!strcmp(values[1].source_sha256,hash));
 return 0;
}
