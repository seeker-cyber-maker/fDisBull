#include "actor_visible_moving.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static uint8_t raw[39];
static bool verify(const uint8_t *p,size_t n,const char *hash,void *opaque){(void)opaque;return n==sizeof raw&&hash[0]=='c'&&!memcmp(p,raw,n);}
static uint8_t costume_raw[128],new_raw[128];
static bool costume_verify(const uint8_t *p,size_t n,const char *hash){return n==128&&((hash[0]=='d'&&!memcmp(p,costume_raw,n))||(hash[0]=='e'&&!memcmp(p,new_raw,n))); }
int main(void){
 raw[0]=39;raw[21]=28;raw[28]=1;const uint8_t b[]={10,20,10,20,10,20,0,0};memcpy(raw+29,b,8);
 ActorLogicActor a[2]={{0}};a[1].generation=7;a[1].room=4;a[1].x=5;a[1].y=15;a[1].facing=90;a[1].moving=8;
 ActorLogicState s={.actors=a,.actor_count=2,.room_context_known=true,.current_room=4,.reset_epoch=3,.room_generation=2,.box_count=1};memset(s.room_sha256,'c',64);
 ActorCostumeLive lives[2]={{0}};lives[1].data.sound_counter=3;lives[1].data.sound_pos=4;ActorCostumeContext c={.count=2,.current=lives};
 ActorGeometryContext g={.room=4,.resource_id=4,.resource_view_id=1u<<29,.room_generation=2,.resource_generation=5,.box_count=1};memset(g.resource_sha256,'c',64);g.flags[0]=1;
 FullResourceEntry room={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=raw,.size=39,.identity={.view_id=1u<<29,.generation=5}};memset(room.identity.sha256,0xcc,32);
 ActorLogicSource src={.kind=3,.source_id=1};memset(src.code_sha256,'a',64);memset(src.catalog_sha256,'b',64);int32_t vars[44]={0};
 ActorShowFrames frames={.stand=1,.init=2,.talk_stop=3};c.old_bundle_no_new_costumes=true; a[1].visible=true;a[1].moving=0;
 ActorCostumePresentation present[2]={{0}};uint16_t palette[512]={0};
 costume_raw[0]=128;costume_raw[4]=3;costume_raw[5]=0x58;costume_raw[7]=60;costume_raw[41]=70;costume_raw[62]=0x11;costume_raw[70]=0;costume_raw[71]=0x80;costume_raw[72]=2;costume_raw[73]=0x82;
 FullResourceEntry old={.kind=FULL_RESOURCE_COSTUME,.id=1,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=costume_raw,.size=128,.identity={.generation=8}};memset(old.identity.sha256,0xdd,32);
 memcpy(new_raw,costume_raw,128);new_raw[110]=17;FullResourceEntry newer=old;newer.id=2;newer.bytes=new_raw;memset(newer.identity.sha256,0xee,32);newer.identity.generation=9;a[1].costume=1;a[1].moving=4;a[1].facing=270;frames.stand=frames.init=frames.talk_stop=0;
 ActorVisibleMovingResult r=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,0,true,true,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,&newer,costume_verify,&frames);
 assert(r.status==AVM_OK&&!r.needs_init_before&&r.old_animation.before.data.needs_init&&r.before_stop.moving==4&&r.after_stop.moving==0&&r.old_animation.request.costume_id==1&&r.rest.show.animations[0].request.costume_id==2&&r.old_animation.request.resource_sha256[0]=='d'&&r.rest.show.animations[0].request.resource_sha256[0]=='e'&&r.rest.show.actor.costume==2&&a[1].costume==1&&a[1].moving==4);
 for(unsigned i=0;i<r.rest.hide_assign.delta_count;i++)assert(r.rest.hide_assign.delta[i].field!=26);
 ActorVisibleMovingResult quiet=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,0,true,false,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,&newer,costume_verify,&frames);
 assert(quiet.status==AVM_OK&&quiet.old_animation.trace_count==0&&quiet.rest.hide_assign.delta_count==0&&quiet.rest.show.after.data.current[0]==r.rest.show.after.data.current[0]);
 newer.resident=0;quiet=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,0,true,true,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,&newer,costume_verify,&frames);
 assert(quiet.status==AVM_NEW_STAGE_PENDING&&quiet.rest.show.status==SHOW_NEED_RESOURCE&&a[1].costume==1&&a[1].moving==4);newer.resident=1;
 r=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,256,true,true,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,&newer,costume_verify,&frames);assert(r.status==AVM_NEED_WALK_SCRIPT);
 old.resident=0;r=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,0,true,true,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,&newer,costume_verify,&frames);assert(r.status==AVM_OLD_ASSET_PENDING&&a[1].moving==4);
 old.resident=1;s.current_room=0;a[1].room=0;
 r=actor_visible_moving(&s,&c,present,2,&g,&src,2,1,2,3,7,0,true,true,(ActorShowScale){1,2},palette,512,&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&old,costume_verify,NULL,NULL,&frames);
 assert(r.status==AVM_OK&&r.room_zero&&r.old_animation.resource_used&&r.zero_actor.costume==2&&!r.zero_actor.visible&&r.zero_presentation.need_bg_reset&&r.zero_palette[3]==3&&a[1].costume==1&&a[1].moving==4);
 for(unsigned i=0;i<r.zero_change.delta_count;i++)assert(r.zero_change.delta[i].field!=26);
 puts("actor visible moving tests passed");return 0;
}
