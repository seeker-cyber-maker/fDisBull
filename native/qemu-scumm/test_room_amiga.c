/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_lifecycle.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static bool yes(const RoomOwnedRequest *q,void *p){(void)q;(void)p;return true;}
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;
 ActorLogicState a={.room_context_known=true,.current_room=2,.reset_epoch=3,.room_generation=4};
 RoomOwnedState s={.do_effect=1,.screen_effect_flag=1,.new_effect=7,.switch_effect=9,.full_redraw=1};s.main_top[0]=123;s.room_palette[5]=42;
 RoomOwnedContext c;assert(!room_owned_init(&c,1,2,hash,&a,&s,1));assert(room_owned_init(&c,2,2,hash,&a,&s,1));
 uint8_t buf[ROOM_OWNED_SNAPSHOT_V2_SIZE],shortbuf[ROOM_OWNED_SNAPSHOT_SIZE];memset(shortbuf,0x55,sizeof shortbuf);
 assert(!room_owned_snapshot_encode(&c,shortbuf,sizeof shortbuf));for(unsigned n=0;n<sizeof shortbuf;n++)assert(shortbuf[n]==0x55);
 assert(room_owned_snapshot_size(&c)==957);assert(room_owned_snapshot_encode_versioned(&c,buf,sizeof buf));assert(!memcmp(buf,"RMO2",4)&&buf[4]==2&&buf[5]==2&&buf[956]==1);
 RoomOwnedRequest q={.epoch=1,.actor_epoch=3,.room_generation=4,.expected_room=2,.source_view_id=1};memcpy(q.catalog_sha256,hash,65);memcpy(q.code_sha256,hash,65);
 RoomAmigaFadePlan plan;
 for(unsigned i=0;i<ROOM_MAIN_DIRTY_COUNT;i++){c.current.main_top[i]=(uint16_t)(i*13);c.current.main_bottom[i]=(uint16_t)(65535-i*7);}
 for(unsigned i=0;i<256;i++){c.current.room_palette[i]=(uint8_t)i;c.current.shadow_palette[i]=(uint8_t)(255-i);}
 for(unsigned flag=0;flag<2;flag++){
  c.current.screen_effect_flag=(uint8_t)flag;c.current.switch_effect=(uint8_t)(flag?231:157);
  RoomOwnedState before=c.current,expected=before;expected.do_effect=0;expected.screen_effect_flag=0;expected.new_effect=expected.switch_effect;
  assert(room_amiga_fade_plan(&c,&q,yes,0,&plan)==ROOM_OWNED_OK);
  assert(!memcmp(&plan.before,&before,sizeof before)&&!memcmp(&plan.after,&expected,sizeof expected)&&!memcmp(&c.current,&before,sizeof before));
 }
 RoomOwnedPlan dos;assert(room_owned_plan_zero(&c,&q,yes,0,&dos)==ROOM_OWNED_INVALID);
 RoomOwnedContext before=c;RoomAmigaFadePlan sentinel;memset(&sentinel,0x5a,sizeof sentinel);plan=sentinel;
 a.reset_epoch++;assert(room_amiga_fade_plan(&c,&q,yes,0,&plan)==ROOM_OWNED_STALE);a.reset_epoch--;assert(!memcmp(&plan,&sentinel,sizeof plan)&&!memcmp(&c,&before,sizeof c));
 c.generation=UINT64_MAX;q.generation=UINT64_MAX;before=c;assert(room_amiga_fade_plan(&c,&q,yes,0,&plan)==ROOM_OWNED_CAPACITY);assert(!memcmp(&plan,&sentinel,sizeof plan)&&!memcmp(&c,&before,sizeof c));
 c.generation=0;q.generation=0;c.current.do_effect=0;assert(room_owned_reset(&c,2)&&c.current.do_effect==1);
 s.do_effect=0;assert(room_owned_init(&c,2,1,hash,&a,&s,1));assert(room_owned_snapshot_encode(&c,shortbuf,sizeof shortbuf));assert(!memcmp(shortbuf,"RMO1",4));for(unsigned version=0;version<=3;version+=3){c.version=(uint8_t)version;memset(shortbuf,0x55,sizeof shortbuf);assert(room_owned_snapshot_size(&c)==0&&!room_owned_snapshot_encode(&c,shortbuf,sizeof shortbuf)&&!room_owned_snapshot_encode_versioned(&c,shortbuf,sizeof shortbuf));for(unsigned i=0;i<sizeof shortbuf;i++)assert(shortbuf[i]==0x55);}c.version=2;assert(room_amiga_fade_plan(&c,&q,yes,0,&plan)==ROOM_OWNED_INVALID);
 RoomOwnedState golden={0};golden.main_top[0]=65535;assert(room_owned_init(&c,2,2,hash,&a,&golden,3));c.generation=2;assert(room_owned_snapshot_encode_versioned(&c,buf,sizeof buf));assert(fwrite(buf,1,sizeof buf,stdout)==sizeof buf);
 return 0;
}
