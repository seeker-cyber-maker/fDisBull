/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/ui_context.h"
#include <assert.h>
int main(void){uint8_t dirty[]={0,1,0};ScummUIContext c={.classic_hidden_profile=true};
 c.ui.initialized=1;c.ui.epoch=1;c.ui.generation=2;c.ui.strip_count=3;c.ui.screen_start_strip=1;c.ui.screen_end_strip=2;c.ui.dirty_strips=dirty;c.ui.mouse_over_box=-1;
 ScummCameraContext camera={0};camera.reset_epoch=1;camera.profile.strip_count_known=true;camera.profile.strip_count=2;camera.current.screen_start_strip=1;
 assert(scumm_ui_viewport_matches(&c,&camera));camera.current.screen_start_strip=0;assert(!scumm_ui_viewport_matches(&c,&camera));camera.current.screen_start_strip=1;
 uint8_t bytes[44];assert(scumm_ui_snapshot_size(&c)==44&&scumm_ui_snapshot_encode(&c,bytes,sizeof bytes));
 assert(bytes[0]==1&&bytes[1]==1&&bytes[3]==1&&bytes[11]==2&&bytes[37]==255&&bytes[41]==0&&bytes[42]==1);
 c.ui.mouse_over_box=128;assert(!scumm_ui_snapshot_encode(&c,bytes,sizeof bytes));c.ui.mouse_over_box=-129;assert(!scumm_ui_snapshot_encode(&c,bytes,sizeof bytes));c.ui.mouse_over_box=-1;
 dirty[1]=2;assert(!scumm_ui_snapshot_encode(&c,bytes,sizeof bytes));dirty[1]=1;c.ui.screen_end_strip=3;assert(!scumm_ui_snapshot_encode(&c,bytes,sizeof bytes));
 return 0;}
