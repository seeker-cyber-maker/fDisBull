/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "ui_context.h"
static void put(uint8_t **p,uint64_t value,unsigned n){for(unsigned i=0;i<n;i++)*(*p)++=(uint8_t)(value>>(8*i));}
bool scumm_ui_viewport_matches(const ScummUIContext *u,const ScummCameraContext *camera){
 if(!u||!camera||!u->ui.initialized||!camera->profile.strip_count_known||camera->profile.strip_count<=0||
    camera->current.screen_start_strip<0||u->ui.epoch!=camera->reset_epoch)return false;
 uint64_t start=(uint32_t)camera->current.screen_start_strip;
 uint64_t end=start+(uint32_t)camera->profile.strip_count-1;
 return end<u->ui.strip_count&&u->ui.screen_start_strip==start&&u->ui.screen_end_strip==end;
}
size_t scumm_ui_snapshot_size(const ScummUIContext *c){return c&&c->ui.initialized&&c->ui.strip_count?41u+c->ui.strip_count:0;}
bool scumm_ui_snapshot_encode(const ScummUIContext *c,uint8_t *out,size_t size){
 size_t n=scumm_ui_snapshot_size(c);if(!n||!out||size<n||!c->classic_hidden_profile||!c->ui.dirty_strips||
 c->ui.background_needs_redraw>1||c->ui.mouse_over_box < -128||c->ui.mouse_over_box > 127||c->ui.screen_start_strip>c->ui.screen_end_strip||c->ui.screen_end_strip>=c->ui.strip_count)return false;
 for(unsigned i=0;i<c->ui.strip_count;i++)if(c->ui.dirty_strips[i]>1)return false;
 uint8_t *p=out;*p++=1;*p++=1;*p++=c->ui.background_needs_redraw;put(&p,c->ui.epoch,8);put(&p,c->ui.generation,8);
 put(&p,c->ui.strip_count,2);put(&p,c->ui.screen_start_strip,2);put(&p,c->ui.screen_end_strip,2);
 put(&p,c->ui.object_draw_queue_count,4);put(&p,c->ui.object_redraw_count,4);put(&p,c->ui.object_strip_redraw_count,4);
 put(&p,(uint32_t)c->ui.mouse_over_box,4);for(unsigned i=0;i<c->ui.strip_count;i++)*p++=c->ui.dirty_strips[i];return true;
}
