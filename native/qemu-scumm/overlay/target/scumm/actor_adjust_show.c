/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_adjust_show.h"
#include <string.h>
static void hex(const uint8_t *s,char h[65]) {static const char x[]="0123456789abcdef";for(unsigned i=0;i<32;i++){h[2*i]=x[s[i]>>4];h[2*i+1]=x[s[i]&15];}h[64]=0;}
static void delta(ActorShowAdjustResult *r,bool capture,ActorShowAdjustField f,int32_t a,int32_t b){if(capture&&a!=b)r->deltas[r->delta_count++]=(ActorShowAdjustDelta){f,a,b};}
ActorShowAdjustResult actor_show_adjust(const ActorLogicState *s,const ActorCostumeContext *costumes,
 const ActorGeometryContext *g,const ActorLogicSource *source,unsigned version,unsigned id,
 uint64_t epoch,uint64_t generation,uint16_t walk_script,bool enhancements_disabled,bool capture_history,ActorShowScale scale,const FullResourceEntry *room,
 ActorGeometryVerifyRoom verify,void *opaque,const int32_t *vars,size_t n,ActorGeometryGame game) {
 ActorShowAdjustResult r={.status=ASA_INVALID};
 if(!s||!costumes||!g||!source||!room||!verify||!s->actors||!costumes->current||
    id>=s->actor_count||costumes->count!=s->actor_count||s->actor_count>256||
    (version!=1&&version!=2)||!enhancements_disabled||s->reset_epoch!=epoch||s->actors[id].generation!=generation||
    !s->room_context_known||!s->current_room||s->current_room!=g->room||
    s->room_generation!=g->room_generation||s->box_count!=g->box_count||
    memcmp(s->room_sha256,g->resource_sha256,65)||room->kind!=FULL_RESOURCE_ROOM||
    room->id!=g->resource_id||room->backing!=FULL_RESOURCE_BACKING_AVAILABLE||
    !room->resident||!room->bytes||room->identity.view_id!=g->resource_view_id||
    room->identity.generation!=g->resource_generation)return r;
 char h[65];hex(room->identity.sha256,h);if(memcmp(h,g->resource_sha256,65))return r;
 if(walk_script){r.status=ASA_NEED_WALK_SCRIPT;return r;}
 ActorLogicActor a=s->actors[id];ActorCostumeLive c=costumes->current[id];
 ActorGeometryRequest q={.source=*source,.version=version,.dialect=ACTOR_LOGIC_CLASSIC,
  .request_id=1,.epoch=epoch,.actor_generation=generation,.room_generation=g->room_generation,
  .actor_id=id,.room=g->room,.input_x=a.x,.input_y=a.y,.box_count=g->box_count};
 memcpy(q.room_sha256,g->resource_sha256,65);
 ActorGeometryPlayerContext player={.game=game};if(vars&&n){player.ego_known=true;player.ego=vars[0];}
 if(vars&&n>43){player.range_known=true;player.range_first=vars[42];player.range_last=vars[43];}
 ActorGeometryBox boxes[255];ActorGeometryCatalog catalog;ActorGeometryResult point;
 ActorGeometryStatus st=actor_geometry_from_room(&q,room->bytes,room->size,verify,opaque,g->flags,g->box_count,&player,boxes,255,&catalog);
 if(st==ACTOR_GEOMETRY_CONTEXT_REQUIRED){r.status=ASA_NEED_PLAYER;return r;}
 if(st!=ACTOR_GEOMETRY_OK||actor_geometry_adjust(&q,&catalog,&point)!=ACTOR_GEOMETRY_OK)return r;
 delta(&r,capture_history,ASAF_X,a.x,point.x);a.x=point.x;delta(&r,capture_history,ASAF_Y,a.y,point.y);a.y=point.y;
 delta(&r,capture_history,ASAF_DEST_BOX,a.walk_dest_box,point.box);a.walk_dest_box=point.box;
 delta(&r,capture_history,ASAF_WALKBOX,a.walkbox,point.box);a.walkbox=point.box;
 delta(&r,capture_history,ASAF_SCALE_Y,scale.y,255);scale.y=255;delta(&r,capture_history,ASAF_SCALE_X,scale.x,255);scale.x=255;
 delta(&r,capture_history,ASAF_DEST_X,a.walk_dest_x,-1);a.walk_dest_x=-1;delta(&r,capture_history,ASAF_MOVING,a.moving,0);a.moving=0;
 delta(&r,capture_history,ASAF_SOUND_COUNTER,c.data.sound_counter,0);c.data.sound_counter=0;
 delta(&r,capture_history,ASAF_SOUND_POS,c.data.sound_pos,0);c.data.sound_pos=0;
 if(point.box!=255&&(g->flags[point.box]&7)&&!a.ignore_turns){delta(&r,capture_history,ASAF_TARGET_FACING,a.target_facing,a.facing);a.target_facing=a.facing;delta(&r,capture_history,ASAF_MOVING,a.moving,4);a.moving|=4;}
 r.status=ASA_OK;r.actor=a;r.costume=c;r.scale=scale;r.selected_box=point.box;return r;
}
