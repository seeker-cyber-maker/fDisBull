#include "overlay/target/scumm/room_color_ops.h"
#include <assert.h>
#include <string.h>
static bool yes(const RoomColorRequest *q,void *p){(void)q;return *(bool *)p;}
int main(void){
 ActorLogicState actor={0};actor.room_context_known=true;actor.current_room=2;actor.reset_epoch=1;actor.room_generation=3;
 RoomOwnedState state={0};RoomOwnedContext c;char hash[65];memset(hash,'a',64);hash[64]=0;
 assert(room_owned_init(&c,1,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,hash,&actor,&state,1));
 RoomColorRequest q={0};q.source.epoch=1;q.source.actor_epoch=1;q.source.room_generation=3;q.source.expected_room=2;memcpy(q.source.catalog_sha256,hash,65);q.selector=2;q.a=-1;q.b=258;
 bool valid=true;RoomColorPlan p;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_OK);assert(p.after.room_palette[0]==255&&p.after.room_palette[1]==255&&p.after.room_palette[2]==2&&p.after.full_redraw==1);assert(!c.current.full_redraw);
 c.version=2;q.b=17;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_OK&&p.after.room_palette[17]==255);
 RoomColorPlan saved=p;q.b=-1;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_INDEX_REQUIRED&&!memcmp(&p,&saved,sizeof p));
 q.b=1;valid=false;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_STALE&&!memcmp(&p,&saved,sizeof p));valid=true;
 q.selector=1;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_SCROLL_DELEGATE);q.selector=31;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_OK&&!memcmp(&p.before,&p.after,sizeof p.before));
 q.selector=2;c.generation=UINT64_MAX;q.source.generation=UINT64_MAX;assert(room_color_plan(&c,&q,yes,&valid,&p)==ROOM_COLOR_CAPACITY);
 return 0;
}
