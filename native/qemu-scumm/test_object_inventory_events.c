/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_inventory_events.h"
#include <assert.h>
#include <string.h>
int main(void){
 char catalog[65],copyhash[65];memset(catalog,'a',64);catalog[64]=0;memset(copyhash,'c',64);copyhash[64]=0;
 ObjectContextEntry rows[3]={0};for(unsigned n=0;n<2;n++){rows[n].copy_kind=OBJECT_CONTEXT_LOCAL;rows[n].source_view_id=536870913+n;rows[n].source_local_slot=n+1;rows[n].object.local_slot=n+1;rows[n].source_size=14;memset(rows[n].source_sha256,'b',64);rows[n].source_sha256[64]=0;}
 int32_t inventory[]={0,3};ObjectContextRuntime ctx={.rows=rows,.row_count=3,.inventory_ids=inventory,.inventory_capacity=2,.mutation_generation=5};
 uint8_t before[]={0,1,0,0},after[]={0,1,1,0},bytes[14]={0},copy[14]={0};bytes[7]=1;bytes[9]=2;
 rows[1].bytes=bytes;rows[2]=rows[0];rows[2].copy_kind=OBJECT_CONTEXT_INVENTORY;rows[2].object.id=3;rows[2].object.inventory_slot=1;rows[2].bytes=copy;
 ObjectInventoryHeadlessUI ui={.strip_count=4,.screen_start_strip=0,.screen_end_strip=3,.generation=8,.dirty_strips=after,.object_redraw_count=0,.object_strip_redraw_count=1,.background_needs_redraw=1,.object_draw_queue_count=0,.mouse_over_box=-1};
 ObjectInventoryHeadlessStage s={.status=OIHH_READY,.operation=OI_PICKUP,.object_id=3,.context_generation=4,.ui_generation=7,
  .source_row_index=0,.dirty_source_row_index=1,.dirty_source_size=14,.dirty_source_bytes_before=bytes,.dirty_strips_before=before,.dirty_strips_after=after,.dirty_strip_count=4,.dirty_strip_events=2,
  .source_view_id=536870913,.source_size=14,.source_local_slot=1,
  .inventory_slot=1,.object_redraw_count_before=UINT32_MAX,.object_redraw_count_after=0,.object_strip_redraw_count_before=UINT32_MAX,.object_strip_redraw_count_after=1,
  .owner_before=15,.owner_after=1,.state_before=0,.state_after=10,.background_needs_redraw_before=0,.background_needs_redraw_after=1,
  .object_draw_queue_count_before=2,.object_draw_queue_count_after=0,.mouse_over_before=2,.mouse_over_after=-1};
 memset(s.source_sha256,'b',64);s.source_sha256[64]=0;
 s.object_stage.inventory_copy=copy;s.object_stage.inventory_copy_size=14;
 ScummTxnIdentity id={0};ScummChange changes[32];ScummTxnBatch batch;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&id,changes,32));
 assert(object_inventory_events(&batch,&s,&ctx,&ui,catalog,copyhash));
 unsigned fields[]={19,20,5,6,6,7,8,1,2,9,1,4,21};assert(batch.count==sizeof(fields)/sizeof(fields[0]));
 for(unsigned n=0;n<batch.count;n++)assert(changes[n].field==fields[n]);
 assert(changes[0].object_copy_kind==OBJECT_CONTEXT_INVENTORY&&changes[0].object_slot==1);
 assert(!strcmp(changes[1].after_source_sha256,copyhash));
 assert(changes[2].before==UINT32_MAX&&changes[2].after==0&&changes[2].source_id==536870914);
 assert(changes[3].before==UINT32_MAX&&changes[3].after==0&&changes[4].before==0&&changes[4].after==1);
 assert(changes[5].subject==2&&changes[5].before==0&&changes[5].after==1);
 size_t old=batch.count;ui.mouse_over_box=0;assert(!object_inventory_events(&batch,&s,&ctx,&ui,catalog,copyhash)&&batch.count==old);ui.mouse_over_box=-1;inventory[1]=4;assert(!object_inventory_events(&batch,&s,&ctx,&ui,catalog,copyhash)&&batch.count==old);inventory[1]=3;rows[2].source_offset=1;assert(!object_inventory_events(&batch,&s,&ctx,&ui,catalog,copyhash)&&batch.count==old);
 return 0;
}
