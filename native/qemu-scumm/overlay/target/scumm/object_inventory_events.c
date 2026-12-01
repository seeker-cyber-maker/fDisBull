/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_inventory_events.h"
#include <string.h>

static bool hash_ok(const char *h){if(!h||h[64])return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return true;}
static void catalog(ScummChange *v,const char *hash){memcpy(v->source_sha256,hash,65);}
static void target(ScummChange *v,const ObjectContextEntry *e,unsigned copy,unsigned slot){
 v->has_object_target=true;v->object_copy_kind=copy;v->object_slot=slot;
 v->object_source_local_slot=e->source_local_slot;v->object_source_offset=e->source_offset;
 v->object_source_size=e->source_size;v->object_source_generation=e->source_generation;
 v->object_source_version=e->source_version;v->object_source_dialect=e->source_dialect;
 v->object_source_old_bundle=e->source_old_bundle;v->source_id=(uint32_t)e->source_view_id;
 memcpy(v->source_sha256,e->source_sha256,65);
}
static void scalar(ScummTxnBatch *b,unsigned domain,unsigned field,unsigned subject,uint64_t before,uint64_t after,const char *hash){
 if(before==after)return;ScummChange v={.domain=domain,.field=field,.subject=subject,.before=before,.after=after};catalog(&v,hash);scumm_txn_change(b,&v);
}
static void dirty(ScummTxnBatch *b,unsigned field,unsigned subject,uint64_t before,uint64_t after,const ObjectContextEntry *e){
 if(before==after)return;ScummChange v={.domain=SCUMM_CHANGE_UI,.field=field,.subject=subject,.before=before,.after=after};target(&v,e,OBJECT_CONTEXT_LOCAL,e->object.local_slot);scumm_txn_change(b,&v);
}
bool object_inventory_events(ScummTxnBatch *b,const ObjectInventoryHeadlessStage *s,
 const ObjectContextRuntime *ctx,const ObjectInventoryHeadlessUI *ui,const char hash[65],const char copyhash[65]){
 if(!b||!s||!ctx||!ui||!hash_ok(hash)||s->status!=OIHH_READY||
    (s->operation!=OI_PICKUP&&s->operation!=OI_SET_OWNER)||s->object_id<=0||
    s->context_generation==UINT64_MAX||s->ui_generation==UINT64_MAX||
    ctx->mutation_generation!=s->context_generation+1||ui->generation!=s->ui_generation+1||
    ui->mouse_over_box!=s->mouse_over_after||ui->object_draw_queue_count!=s->object_draw_queue_count_after||
    ui->object_redraw_count!=s->object_redraw_count_after||ui->object_strip_redraw_count!=s->object_strip_redraw_count_after||
    ui->background_needs_redraw!=s->background_needs_redraw_after)return false;
 const ObjectContextEntry *copy=NULL,*geometry=NULL;unsigned lo=0,hi=0;
 if(s->operation==OI_PICKUP){
  if(!hash_ok(copyhash)||!s->dirty_strips_before||!s->dirty_strips_after||!s->dirty_source_bytes_before||
     s->dirty_source_size<10||s->source_row_index>=ctx->row_count||s->dirty_source_row_index>=ctx->row_count||
     s->dirty_strip_count!=ui->strip_count||!ui->dirty_strips||
     memcmp(ui->dirty_strips,s->dirty_strips_after,ui->strip_count)||
     !s->object_stage.inventory_copy||!s->object_stage.inventory_copy_size||
     !ctx->inventory_ids||s->inventory_slot>=ctx->inventory_capacity||ctx->inventory_ids[s->inventory_slot]!=s->object_id)return false;
  copy=&ctx->rows[s->source_row_index];geometry=&ctx->rows[s->dirty_source_row_index];
  if(copy->copy_kind!=OBJECT_CONTEXT_LOCAL||geometry->copy_kind!=OBJECT_CONTEXT_LOCAL||
     copy->source_view_id!=s->source_view_id||copy->source_generation!=s->source_generation||
     copy->source_offset!=s->source_offset||copy->source_size!=s->source_size||
     copy->source_local_slot!=s->source_local_slot||memcmp(copy->source_sha256,s->source_sha256,65)||
     copy->source_view_id>UINT32_MAX||geometry->source_view_id>UINT32_MAX||
     !hash_ok(copy->source_sha256)||!hash_ok(geometry->source_sha256))return false;
  if(!geometry->bytes||geometry->source_size!=s->dirty_source_size||
     memcmp(geometry->bytes,s->dirty_source_bytes_before,s->dirty_source_size))return false;
  bool inserted=false;
  for(unsigned n=0;n<ctx->row_count;n++){
   const ObjectContextEntry *e=&ctx->rows[n];
   if(e->copy_kind==OBJECT_CONTEXT_INVENTORY && e->object.inventory_slot==s->inventory_slot && e->object.id==s->object_id){
    if(inserted||!e->bytes||e->source_size!=s->object_stage.inventory_copy_size||
       e->source_view_id!=copy->source_view_id||e->source_generation!=copy->source_generation||
       e->source_offset!=copy->source_offset||e->source_local_slot!=copy->source_local_slot||
       e->source_kind!=copy->source_kind||e->source_id!=copy->source_id||e->source_version!=copy->source_version||
       e->source_dialect!=copy->source_dialect||e->source_old_bundle!=copy->source_old_bundle||
       memcmp(e->span_sha256,copy->span_sha256,65)||
       memcmp(e->source_sha256,copy->source_sha256,65)||memcmp(e->bytes,s->object_stage.inventory_copy,e->source_size))return false;
    inserted=true;
   }
  }
  if(!inserted)return false;
  unsigned x=s->dirty_source_bytes_before[7],w=s->dirty_source_bytes_before[9];
  lo=x>ui->screen_start_strip?x:ui->screen_start_strip;hi=x+w;
  unsigned end=(unsigned)ui->screen_end_strip+1;if(hi>end)hi=end;if(lo>end)lo=end;if(hi<lo)hi=lo;
  if(hi>ui->strip_count||hi-lo!=s->dirty_strip_events||
     (uint32_t)(s->object_redraw_count_before+1)!=s->object_redraw_count_after||
     (uint32_t)(s->object_strip_redraw_count_before+(hi-lo))!=s->object_strip_redraw_count_after)return false;
  for(unsigned n=0;n<ui->strip_count;n++)if(s->dirty_strips_after[n]!=(n>=lo&&n<hi?1:s->dirty_strips_before[n]))return false;
 }
 if(s->operation==OI_PICKUP){
  ScummChange v={.domain=SCUMM_CHANGE_OBJECT,.field=19,.subject=(uint32_t)s->object_id,.before=0,.after=(uint32_t)s->object_id};
  target(&v,copy,OBJECT_CONTEXT_INVENTORY,s->inventory_slot);scumm_txn_change(b,&v);
  v.field=20;v.after=s->object_stage.inventory_copy_size;memcpy(v.after_source_sha256,copyhash,65);scumm_txn_change(b,&v);
  dirty(b,5,0,s->object_redraw_count_before,s->object_redraw_count_after,geometry);
  uint32_t counter=s->object_strip_redraw_count_before;
  for(unsigned n=lo;n<hi;n++){uint32_t next=counter+1;dirty(b,6,0,counter,next,geometry);counter=next;dirty(b,7,n,s->dirty_strips_before[n],s->dirty_strips_after[n],geometry);}
  dirty(b,8,0,s->background_needs_redraw_before,s->background_needs_redraw_after,geometry);
 }
 scalar(b,SCUMM_CHANGE_OBJECT,SCUMM_OBJECT_OWNER,s->object_id,s->owner_before,s->owner_after,hash);
 if(s->operation==OI_PICKUP){
  scalar(b,SCUMM_CHANGE_OBJECT,SCUMM_OBJECT_STATE,s->object_id,s->state_before,s->state_after,hash);
  scalar(b,SCUMM_CHANGE_UI,9,0,s->object_draw_queue_count_before,s->object_draw_queue_count_after,hash);
 }
 if(s->mouse_over_before!=s->mouse_over_after){ScummChange v={.domain=SCUMM_CHANGE_UI,.field=SCUMM_UI_MOUSE_OVER,.value_kind=SCUMM_VALUE_SIGNED,.before_signed=s->mouse_over_before,.after_signed=s->mouse_over_after};catalog(&v,hash);scumm_txn_change(b,&v);}
 scalar(b,SCUMM_CHANGE_UI,SCUMM_UI_GENERATION,0,s->ui_generation,ui->generation,hash);
 scalar(b,SCUMM_CHANGE_OBJECT,21,0,s->context_generation,ctx->mutation_generation,hash);
 return true;
}
