/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/ui_catalog.h"
#include <assert.h>
int main(void){const char *json="{\"classic_hidden_profile\":true,\"background_needs_redraw\":false,\"strip_count\":4,\"screen_start_strip\":1,\"screen_end_strip\":2,\"object_draw_queue_count\":0,\"object_redraw_count\":2,\"object_strip_redraw_count\":3,\"mouse_over_box\":-1,\"dirty_strips\":[0,1,0,1]}";
 QDict *d=qobject_to(QDict,qobject_from_json(json,&error_abort));char hash[65];memset(hash,'a',64);hash[64]=0;Error *err=NULL;ScummUIContext *u=NULL;
 ScummCameraContext camera={0};camera.reset_epoch=3;camera.profile.strip_count_known=true;camera.profile.strip_count=2;camera.current.screen_start_strip=1;memcpy(camera.catalog_sha256,hash,65);
 assert(scumm_ui_catalog_admit(d,2,0,3,&camera,hash,&u,&err)&&!err&&u->ui.mouse_over_box==-1);
 u->ui.mouse_over_box=5;u->ui.dirty_strips[1]=0;assert(object_inventory_headless_ui_reset(&u->ui,3,4)==OIHH_READY);
 assert(u->ui.mouse_over_box==-1&&u->ui.dirty_strips[1]==1&&!scumm_ui_viewport_matches(u,&camera));camera.reset_epoch=4;assert(scumm_ui_viewport_matches(u,&camera));
 scumm_ui_catalog_free(u);u=(void *)(uintptr_t)1;camera.catalog_sha256[0]='b';
 assert(!scumm_ui_catalog_admit(d,2,0,4,&camera,hash,&u,&err)&&err&&u==(void *)(uintptr_t)1);error_free(err);err=NULL;camera.catalog_sha256[0]='a';
 for(int value=-129;value<=128;value+=257){qdict_put_int(d,"mouse_over_box",value);err=NULL;
 assert(!scumm_ui_catalog_admit(d,2,0,4,&camera,hash,&u,&err)&&err&&u==(void *)(uintptr_t)1);error_free(err);}
 qdict_put_int(d,"mouse_over_box",-1);err=NULL;
 camera.current.screen_start_strip=0;
 assert(!scumm_ui_catalog_admit(d,2,0,4,&camera,hash,&u,&err)&&err&&u==(void *)(uintptr_t)1);error_free(err);qobject_unref(d);puts("UI catalog tests passed");}
