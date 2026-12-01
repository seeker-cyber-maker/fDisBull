#include "actor_adjust_show.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static uint8_t raw[39];
static bool verify(const uint8_t *p,size_t n,const char *hash,void *opaque){(void)opaque;return n==sizeof raw&&hash[0]=='c'&&!memcmp(p,raw,n);}
int main(void){
 raw[0]=39;raw[21]=28;raw[28]=1;const uint8_t b[]={10,20,10,20,10,20,0,0};memcpy(raw+29,b,8);
 ActorLogicActor a[2]={{0}};a[1].generation=7;a[1].room=4;a[1].x=5;a[1].y=15;a[1].facing=90;a[1].moving=8;
 ActorLogicState s={.actors=a,.actor_count=2,.room_context_known=true,.current_room=4,.reset_epoch=3,.room_generation=2,.box_count=1};memset(s.room_sha256,'c',64);
 ActorCostumeLive lives[2]={{0}};lives[1].data.sound_counter=3;lives[1].data.sound_pos=4;ActorCostumeContext c={.count=2,.current=lives};
 ActorGeometryContext g={.room=4,.resource_id=4,.resource_view_id=1u<<29,.room_generation=2,.resource_generation=5,.box_count=1};memset(g.resource_sha256,'c',64);g.flags[0]=1;
 FullResourceEntry room={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=raw,.size=39,.identity={.view_id=1u<<29,.generation=5}};memset(room.identity.sha256,0xcc,32);
 ActorLogicSource src={.kind=3,.source_id=1};memset(src.code_sha256,'a',64);memset(src.catalog_sha256,'b',64);int32_t vars[44]={0};
 ActorShowAdjustResult r=actor_show_adjust(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER);
 assert(r.status==ASA_OK&&r.actor.x==10&&r.actor.y==15&&r.actor.walkbox==0&&r.actor.walk_dest_box==0&&r.actor.walk_dest_x==-1&&r.actor.moving==4&&r.actor.target_facing==90&&r.scale.x==255&&r.scale.y==255&&r.costume.data.sound_counter==0&&r.costume.data.sound_pos==0);
 const ActorShowAdjustField expected[]={ASAF_X,ASAF_SCALE_Y,ASAF_SCALE_X,ASAF_DEST_X,ASAF_MOVING,ASAF_SOUND_COUNTER,ASAF_SOUND_POS,ASAF_TARGET_FACING,ASAF_MOVING};
 assert(r.delta_count==sizeof expected/sizeof expected[0]);for(unsigned i=0;i<r.delta_count;i++)assert(r.deltas[i].field==expected[i]);
 assert(a[1].x==5&&lives[1].data.sound_counter==3);
 ActorShowAdjustResult quiet=actor_show_adjust(&s,&c,&g,&src,2,1,3,7,0,true,false,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER);
 assert(quiet.status==ASA_OK&&quiet.delta_count==0&&quiet.actor.x==r.actor.x&&quiet.actor.moving==r.actor.moving&&quiet.scale.x==r.scale.x);
 r=actor_show_adjust(&s,&c,&g,&src,1,1,3,7,256,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_MANIAC);assert(r.status==ASA_NEED_WALK_SCRIPT);
 r=actor_show_adjust(&s,&c,&g,&src,1,1,3,7,0,false,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_MANIAC);assert(r.status==ASA_INVALID);
 raw[29]=30;r=actor_show_adjust(&s,&c,&g,&src,2,1,3,7,0,true,true,(ActorShowScale){1,2},&room,verify,NULL,vars,44,ACTOR_GAME_OTHER);assert(r.status==ASA_INVALID);
 puts("actor show adjustment tests passed");
}
