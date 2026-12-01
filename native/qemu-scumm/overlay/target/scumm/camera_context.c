/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "camera_context.h"
#include <limits.h>
static bool state_ok(const ScummCameraState *s){return s->current_x>=INT16_MIN&&s->current_x<=INT16_MAX&&s->destination_x>=INT16_MIN&&s->destination_x<=INT16_MAX&&s->mode<=SCUMM_CAMERA_PAN&&s->moving_to_actor<=1;}
bool scumm_camera_context_validate(const ScummCameraContext *c,uint32_t count){
 if(!c||!count||count>65536||!state_ok(&c->current)||!state_ok(&c->initial)||c->catalog_sha256[64])return false;
 for(unsigned i=0;i<64;i++)if(!((c->catalog_sha256[i]>='0'&&c->catalog_sha256[i]<='9')||(c->catalog_sha256[i]>='a'&&c->catalog_sha256[i]<='f')))return false;
 int32_t b[]={c->bindings.position,c->bindings.minimum,c->bindings.maximum,c->bindings.fast,c->bindings.scroll_script};
 for(unsigned i=0;i<5;i++)if(b[i]<-1||(b[i]>=0&&(uint32_t)b[i]>=count))return false;
 return true;
}
bool scumm_camera_context_reset(ScummCameraContext *c,uint64_t epoch){if(!c||epoch<=c->reset_epoch||c->current.generation==UINT64_MAX)return false;uint64_t g=c->current.generation+1;c->current=c->initial;c->current.generation=g;c->reset_epoch=epoch;return true;}
static void le(uint8_t **p,uint64_t x,unsigned n){for(unsigned i=0;i<n;i++)*(*p)++=(uint8_t)(x>>(8*i));}
bool scumm_camera_snapshot_encode(const ScummCameraContext *c,uint8_t *out,size_t size){if(!c||!out||size<SCUMM_CAMERA_SNAPSHOT_SIZE||!state_ok(&c->current))return false;uint8_t *p=out;*p++=1;le(&p,c->reset_epoch,8);const ScummCameraState *s=&c->current;le(&p,(uint32_t)s->current_x,4);le(&p,(uint32_t)s->destination_x,4);le(&p,(uint32_t)s->screen_start_strip,4);le(&p,(uint32_t)s->left_trigger,4);le(&p,(uint32_t)s->right_trigger,4);*p++=s->mode;*p++=s->follow_actor;*p++=s->moving_to_actor;le(&p,s->generation,8);return true;}
