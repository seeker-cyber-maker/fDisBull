#include "actor_show_pipeline.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static uint8_t raw[39];
static bool verify(const uint8_t *p,size_t n,const char *hash,void *opaque){(void)opaque;return n==sizeof raw&&hash[0]=='c'&&!memcmp(p,raw,n);}
static uint8_t costume_raw[128];
static bool check_costume(const uint8_t *p,size_t n,const char *hash){return n==sizeof costume_raw&&hash[0]=='d'&&!memcmp(p,costume_raw,n);}
int main(void){
 raw[0]=39;raw[21]=28;raw[28]=1;const uint8_t b[]={10,20,10,20,10,20,0,0};memcpy(raw+29,b,8);
 ActorLogicActor a[2]={{0}};a[1].generation=7;a[1].room=4;a[1].x=5;a[1].y=15;a[1].facing=90;a[1].moving=8;
 ActorLogicState s={.actors=a,.actor_count=2,.room_context_known=true,.current_room=4,.reset_epoch=3,.room_generation=2,.box_count=1};memset(s.room_sha256,'c',64);
 ActorCostumeLive lives[2]={{0}};lives[1].data.sound_counter=3;lives[1].data.sound_pos=4;ActorCostumeContext c={.count=2,.current=lives};
 ActorGeometryContext g={.room=4,.resource_id=4,.resource_view_id=1u<<29,.room_generation=2,.resource_generation=5,.box_count=1};memset(g.resource_sha256,'c',64);g.flags[0]=1;
 FullResourceEntry room={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=raw,.size=39,.identity={.view_id=1u<<29,.generation=5}};memset(room.identity.sha256,0xcc,32);
 ActorLogicSource src={.kind=3,.source_id=1};memset(src.code_sha256,'a',64);memset(src.catalog_sha256,'b',64);int32_t vars[44]={0};
 ActorShowFrames frames={.stand=1,.init=2,.talk_stop=3};c.old_bundle_no_new_costumes=true; a[1].visible=false;
 ActorShowResult r=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,NULL,NULL,&frames);
 assert(r.status==SHOW_OK&&r.actor.visible&&r.actor.need_redraw&&r.actor.x==10&&r.actor.moving==0&&r.scale.x==255&&!r.resource_used);
 assert(!a[1].visible&&a[1].x==5&&lives[1].data.sound_counter==3);
 costume_raw[0]=128;costume_raw[4]=3;costume_raw[5]=0x58;costume_raw[7]=60;costume_raw[41]=70;costume_raw[62]=0x11;costume_raw[70]=0;costume_raw[71]=0x80;costume_raw[72]=2;costume_raw[73]=0x82;
 FullResourceEntry cr={.kind=FULL_RESOURCE_COSTUME,.id=1,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=costume_raw,.size=128,.identity={.generation=9}};memset(cr.identity.sha256,0xdd,32);
 a[1].costume=1;a[1].facing=270;frames.stand=frames.init=frames.talk_stop=0;
 r=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&cr,check_costume,&frames);
 assert(r.status==SHOW_OK&&r.resource_used&&r.animations[0].trace_count==1&&r.animations[1].trace_count==1&&r.animations[2].trace_count==1&&r.after.data.current[0]==0x8002);
 assert(a[1].x==5&&lives[1].data.current[0]==0);
 cr.resident=0;
 ActorShowResult unavailable=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&cr,check_costume,&frames);
 assert(unavailable.status==SHOW_NEED_RESOURCE&&a[1].x==5&&lives[1].data.current[0]==0);cr.resident=1;
 costume_raw[5]=0;ActorShowResult corrupted=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&cr,check_costume,&frames);
 assert(corrupted.status==SHOW_BAD_RESOURCE&&a[1].x==5&&lives[1].data.current[0]==0);costume_raw[5]=0x58;
 frames.stand=56;frames.init=56;frames.talk_stop=0;
 ActorShowResult redirected=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&cr,check_costume,&frames);
 assert(redirected.status==SHOW_OK&&redirected.animations[0].request.frame==56&&redirected.animations[1].request.frame==56);
 ActorShowResult quiet=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,false,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,&cr,check_costume,&frames);
 assert(quiet.status==SHOW_OK&&quiet.adjustment.delta_count==0&&quiet.animations[0].trace_count==0&&quiet.after.data.current[0]==redirected.after.data.current[0]);
 a[1].costume=0;frames.stand=1;frames.talk_stop=3;
 frames.init=62;r=actor_show_stage(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER,NULL,NULL,&frames);
 assert(r.status==SHOW_BAD_FRAME&&!a[1].visible&&lives[1].data.sound_counter==3);
 puts("actor show pipeline tests passed");return 0;
}
