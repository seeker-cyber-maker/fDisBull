/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/camera_catalog.h"
#include <assert.h>
int main(void){
 const char *json="{\"current_x\":120,\"destination_x\":300,\"screen_start_strip\":-4,\"left_trigger\":10,\"right_trigger\":30,\"mode\":3,\"follow_actor\":1,\"moving_to_actor\":1,\"screen_width\":320,\"room_width\":640,\"strip_count\":40,\"room_id\":4,\"room_generation\":3,\"room_known\":true,\"trigger_known\":true,\"strip_known\":true,\"strip_count_known\":true,\"snap_scroll\":false}";
 char hash[65];memset(hash,'a',64);hash[64]=0;
 for(unsigned version=0;version<3;version++){
  QDict *d=qobject_to(QDict,qobject_from_json(json,&error_abort));ScummCameraContext *c=NULL;Error *err=NULL;
  assert(scumm_camera_catalog_admit(d,version,0,4,64,hash,&c,&err)&&!err);
  assert(c->bindings.position==2&&c->bindings.minimum==(version?23:-1)&&c->bindings.maximum==(version?24:-1)&&c->bindings.fast==-1&&c->bindings.scroll_script==-1);
  uint8_t b[SCUMM_CAMERA_SNAPSHOT_SIZE];assert(scumm_camera_snapshot_encode(c,b,sizeof b)&&b[0]==1&&b[1]==4);
  c->current.current_x=150;assert(scumm_camera_context_reset(c,5)&&c->current.current_x==120&&c->current.generation==1);
  assert(!scumm_camera_context_reset(c,5));scumm_camera_catalog_free(c);qobject_unref(d);
 }
 QDict *d=qobject_to(QDict,qobject_from_json(json,&error_abort));ScummCameraContext *out=(void *)(uintptr_t)1;Error *err=NULL;
 assert(!scumm_camera_catalog_admit(d,1,0,4,24,hash,&out,&err)&&err&&out==(void *)(uintptr_t)1);error_free(err);err=NULL;
 assert(!scumm_camera_catalog_admit(d,1,1,4,64,hash,&out,&err)&&err&&out==(void *)(uintptr_t)1);error_free(err);qobject_unref(d);
 puts("camera catalog tests passed");
}
