/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_start_events.h"
#include <assert.h>
#include <string.h>

static void hash(char out[65]) {memset(out,'a',64);out[64]=0;}
int main(void)
{
 RoomContinuationIdentity parent={.epoch=10,.id=3,.parent_view=7,.parent_slot=2,
  .parent_generation=4,.parent_pc=9,.source_kind=1,.opcode=0x72,.room_epoch=5,
  .room_generation_owned=6};
 hash(parent.body_sha256);hash(parent.catalog_sha256);
 RoomStartPlan plan={0};
 plan.fade.request.epoch=5;plan.fade.request.generation=6;
 plan.fade.request.source_view_id=7;plan.fade.request.slot=2;
 plan.fade.request.slot_generation=4;plan.fade.request.pc=9;
 hash(plan.fade.request.code_sha256);hash(plan.fade.request.catalog_sha256);
 plan.stop.before_message.have_msg=17;plan.stop.before_message.talk_delay=23;
 plan.stop.before_message.keep_text=true;
 plan.stop.after_message.have_msg=0;plan.stop.after_message.talk_delay=0;
 plan.stop.before_ui.next_left=4;plan.stop.before_ui.next_top=5;
 plan.stop.after_ui.next_left=7;plan.stop.after_ui.next_top=18;
 plan.fade.before.do_effect=1;plan.fade.before.screen_effect_flag=1;
 plan.fade.before.new_effect=7;plan.fade.after.new_effect=9;
 DialogContext dialog={0};dialog.message=plan.stop.after_message;dialog.ui=plan.stop.after_ui;
 AudioTalkState speech=plan.stop.after_speech;
 RoomOwnedContext room={.epoch=5,.generation=7};
 room.current=plan.fade.after;hash(room.catalog_sha256);
 ScummChange changes[8]={0};ScummTxnBatch batch={0};
 ScummTxnIdentity identity={.phase=SCUMM_TXN_PARTIAL,.operation_id=3,
  .transition_epoch=10,.transition_id=3,.source_kind=3,.source_id=7,
  .slot=2,.slot_generation=4,.pc=9,.opcode=0x72,.retired=11};
 hash(identity.code_sha256);
 assert(scumm_txn_begin(&batch,SCUMM_OBS_DISASM|SCUMM_OBS_SCENE,&identity,changes,8));
 assert(room_start_events(&batch,&plan,&parent,&dialog,&speech,&room));
 assert(batch.total==8&&batch.count==8);
 const uint16_t domains[]={SCUMM_CHANGE_DIALOG,SCUMM_CHANGE_DIALOG,SCUMM_CHANGE_DIALOG,
  SCUMM_CHANGE_TEXT_UI,SCUMM_CHANGE_TEXT_UI,SCUMM_CHANGE_ROOM,SCUMM_CHANGE_ROOM,SCUMM_CHANGE_ROOM};
 const uint16_t fields[]={1,2,5,1,2,6,7,8};
 for(unsigned n=0;n<8;n++)assert(changes[n].domain==domains[n]&&changes[n].field==fields[n]&&
  changes[n].source_id==0&&!strcmp(changes[n].source_sha256,parent.catalog_sha256));
 assert(changes[0].value_kind==SCUMM_VALUE_UNSIGNED&&changes[0].before==17&&changes[0].after==0);
 assert(changes[4].before_signed==5&&changes[4].after_signed==18);
 assert(changes[7].before==7&&changes[7].after==9);
 ScummTxnRecord records[8]={0};ScummTxnJournal journal={.records=records,.capacity=8,.epoch=1};
 assert(scumm_txn_commit(&journal,&batch));
 assert(journal.count==8&&journal.eligible[0]==0&&journal.eligible[1]==8);
 for(unsigned n=0;n<8;n++)assert(records[n].channel==1&&records[n].identity.phase==SCUMM_TXN_PARTIAL&&
  records[n].identity.transition_epoch==10&&records[n].identity.transition_id==3&&records[n].identity.retired==11);
 ScummTxnJournal full={.records=records,.capacity=0,.epoch=1};
 assert(scumm_txn_commit(&full,&batch));
 assert(full.count==0&&full.eligible[0]==0&&full.eligible[1]==8&&full.dropped[1]==8);
 identity.transition_id=4;
 assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,8));
 assert(!room_start_events(&batch,&plan,&parent,&dialog,&speech,&room)&&batch.total==0);
 identity.transition_id=3;
 identity.code_sha256[0]='b';
 assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,8));
 assert(!room_start_events(&batch,&plan,&parent,&dialog,&speech,&room)&&batch.total==0);
 identity.code_sha256[0]='a';room.current.new_effect=8;
 assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,8));
 assert(!room_start_events(&batch,&plan,&parent,&dialog,&speech,&room)&&batch.total==0);
 room.current.new_effect=9;
 assert(scumm_txn_begin(&batch,0,&identity,changes,8));
 assert(batch.mask==0&&batch.total==0);
 assert(scumm_txn_commit(&journal,&batch)&&journal.count==8);
 return 0;
}
