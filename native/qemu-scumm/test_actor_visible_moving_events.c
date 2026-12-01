#include "actor_visible_moving_events.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
int main(void){
 ScummChange rows[64]={{0}};ScummTxnBatch b={.changes=rows,.capacity=64,.mask=2};char cat[65],asset[65];memset(cat,'a',64);cat[64]=0;memset(asset,'b',64);asset[64]=0;
 ActorVisiblePipelineResult r={.status=AVP_OK,.history_captured=true};r.hide_assign.delta_count=2;r.hide_assign.delta[0]=(ActorCostumeVisibleDelta){7,1,1,0};r.hide_assign.delta[1]=(ActorCostumeVisibleDelta){25,256,9,0};
 r.hide_assign.delta[2]=(ActorCostumeVisibleDelta){34,256,0,65535};r.hide_assign.delta_count=3;
 r.show.actor.costume=1;r.show.resource_used=true;r.show.adjustment.delta_count=1;r.show.adjustment.deltas[0]=(ActorShowAdjustDelta){ASAF_WALKBOX,3,4};
 r.show.before_reset.data.anim_counter=3;r.show.after_reset.data.anim_counter=0;
 for(unsigned i=0;i<3;i++)r.show.animations[i].request.actor_id=1;
 r.show.animations[1].status=r.show.animations[2].status=ACB_UNCHANGED;r.show.animations[0].status=ACB_CHANGED;r.show.animations[0].trace_count=1;r.show.animations[0].resource_used=true;memcpy(r.show.animations[0].request.resource_sha256,asset,65);
 r.show.animations[0].trace[0].after.data.current[0]=4;
 r.show.actor_before_final_stop.moving=4;r.show.actor.moving=0;r.show.actor.visible=true;
 assert(actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true));assert(b.count==9);
 assert(rows[0].field==7&&rows[1].field==34&&rows[2].field==41&&rows[3].domain==SCUMM_CHANGE_RESOURCE&&rows[4].field==SCUMM_ACTOR_COSTUME_ANIM_COUNTER);
 assert(rows[5].field==SCUMM_ACTOR_COSTUME_CURRENT&&rows[5].source_id==(1u<<29)&&rows[6].field==SCUMM_ACTOR_MOVING&&rows[7].field==SCUMM_ACTOR_VISIBLE&&rows[8].field==SCUMM_ACTOR_FULL_PALETTE);
 for(unsigned field=33;field<=37;field++){
  ScummChange local[64];ScummTxnBatch dense={.changes=local,.capacity=64,.mask=2};
  r.hide_assign.delta[2]=(ActorCostumeVisibleDelta){field,(1u<<8)|15,0,1};
  assert(actor_visible_events(&dense,&r,1,cat,1u<<29,1,asset,true));
  r.hide_assign.delta[2].subject=(1u<<8)|16;size_t count=dense.count;
  assert(!actor_visible_events(&dense,&r,1,cat,1u<<29,1,asset,true)&&dense.count==count);
 }
 r.hide_assign.delta[2]=(ActorCostumeVisibleDelta){34,256,0,65535};
 ScummChange short_rows[2];ScummTxnBatch small={.changes=short_rows,.capacity=2,.mask=2};
 assert(actor_visible_events(&small,&r,1,cat,1u<<29,1,asset,true)&&small.count==2&&small.total==9);
 r.history_captured=false;assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==9);r.history_captured=true;
 size_t previous=b.count;r.show.animations[0].request.actor_id=2;assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==previous);r.show.animations[0].request.actor_id=1;
 assert(!actor_visible_events(&b,&r,1,cat,1u<<29,2,asset,true)&&b.count==previous);
 assert(!actor_visible_events(&b,&r,1,cat,1,1,asset,true)&&b.count==previous);
 r.show.animations[0].request.resource_sha256[0]='c';assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==previous);r.show.animations[0].request.resource_sha256[0]='b';
 r.hide_assign.delta[0].subject=2;assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==previous);r.hide_assign.delta[0].subject=1;
 r.hide_assign.delta[1].subject=512;assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==previous);r.hide_assign.delta[1].subject=256;
 r.show.adjustment.deltas[0].field=99;assert(!actor_visible_events(&b,&r,1,cat,1u<<29,1,asset,true)&&b.count==previous);
 r.show.adjustment.deltas[0].field=ASAF_WALKBOX;
 ActorVisibleMovingResult moving={.status=AVM_OK,.history_captured=true,.rest=r};moving.before_stop.moving=4;moving.after_stop.moving=0;
 moving.old_animation.status=ACB_CHANGED;moving.old_animation.request.actor_id=1;moving.old_animation.request.costume_id=2;
 moving.old_animation.resource_used=true;moving.old_animation.trace_count=1;moving.old_animation.before.anim_progress=2;
 char oldhash[65];memset(oldhash,'c',64);oldhash[64]=0;memcpy(moving.old_animation.request.resource_sha256,oldhash,65);
 ScummChange ordered[64]={{0}};ScummTxnBatch m={.changes=ordered,.capacity=64,.mask=2};
 assert(actor_visible_moving_events(&m,&moving,1,cat,(1u<<29)+1,2,oldhash,true,1u<<29,1,asset,true));
 assert(ordered[0].field==SCUMM_ACTOR_COSTUME_NEEDS_INIT&&ordered[1].field==SCUMM_ACTOR_MOVING&&ordered[2].field==SCUMM_ACTOR_COSTUME_ANIM_PROGRESS&&ordered[2].source_id==(1u<<29)+1&&ordered[3].domain==SCUMM_CHANGE_RESOURCE&&ordered[3].source_id==(1u<<29)+1);
 size_t n=m.count;moving.old_animation.request.resource_sha256[0]='d';assert(!actor_visible_moving_events(&m,&moving,1,cat,(1u<<29)+1,2,oldhash,true,1u<<29,1,asset,true)&&m.count==n);
 moving.old_animation.request.resource_sha256[0]='c';moving.room_zero=true;moving.zero_change.status=ACV_CHANGED;moving.zero_change.delta_count=1;moving.zero_change.delta[0]=(ActorCostumeVisibleDelta){7,1,1,0};
 ScummTxnBatch zero={.changes=ordered,.capacity=64,.mask=2};assert(actor_visible_moving_events(&zero,&moving,1,cat,(1u<<29)+1,2,oldhash,true,0,0,NULL,false));
 assert(ordered[0].field==SCUMM_ACTOR_COSTUME_NEEDS_INIT&&ordered[1].field==SCUMM_ACTOR_MOVING&&ordered[3].domain==SCUMM_CHANGE_RESOURCE&&ordered[zero.count-1].field==SCUMM_ACTOR_VISIBLE);
 puts("actor moving visible event tests passed");
}
