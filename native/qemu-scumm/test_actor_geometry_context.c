/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_geometry_context.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t trusted[39];
static bool verify(const uint8_t *p,size_t n,const char *sha,void *opaque) {
 (void)opaque;return n==sizeof trusted && sha[0]=='c' && !memcmp(p,trusted,n);
}
int main(void) {
 trusted[0]=39;trusted[21]=28;trusted[28]=1;
 const uint8_t box[]={10,20,10,20,10,20,0,0};memcpy(trusted+29,box,8);
 ActorLogicActor actors[2]={{0}};actors[1].room=4;actors[1].generation=7;
 ActorLogicState state={.actors=actors,.actor_count=2,.room_context_known=true,.current_room=4,
                        .reset_epoch=3,.room_generation=2,.box_count=1};
 memset(state.room_sha256,'c',64);
 ActorGeometryContext ctx={.room=4,.resource_id=4,.resource_view_id=1u<<29,
                            .room_generation=2,.resource_generation=5,.box_count=1};
 memset(ctx.resource_sha256,'c',64);
 FullResourceEntry resource={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,
   .resident=1,.bytes=trusted,.size=39,.identity={.view_id=1u<<29,.generation=5}};
 memset(resource.identity.sha256,0xcc,32);
 ActorLogicRequest q={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.op=ACTOR_LOGIC_WALK,
   .actor_id=1,.value=15,.extra=15,.request_id=1,.reset_epoch=3};
 q.source.kind=3;q.source.source_id=1;q.source.slot=1;q.source.slot_generation=2;
 memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);
 int32_t vars[44]={0};ActorLogicResult result={0};
 uint8_t snapshot[91];assert(actor_geometry_context_snapshot_size(&ctx)==sizeof snapshot);
 assert(actor_geometry_context_snapshot_encode(&ctx,snapshot,sizeof snapshot));
 ActorLogicActor before=actors[1];resource.resident=0;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_INVALID);
 assert(!memcmp(&before,&actors[1],sizeof before));resource.resident=1;
 state.room_generation=3;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_INVALID);
 assert(!memcmp(&before,&actors[1],sizeof before));state.room_generation=2;
 uint8_t altered[39];memcpy(altered,trusted,sizeof altered);altered[29]=30;resource.bytes=altered;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_INVALID);
 assert(!memcmp(&before,&actors[1],sizeof before));resource.bytes=trusted;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_CHANGED);
 assert(actors[1].walk_dest_x==15&&actors[1].walk_dest_y==15&&actors[1].walk_dest_box==0&&
        actors[1].walk_dest_dir==-1&&actors[1].walk_point3_x==32000&&!state.geometry_pending);
 assert(result.followup_pending&&(result.needs&ACTOR_NEEDS_TICKS));
 q.value=65537;q.request_id=2;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_CHANGED);
 assert(result.value==65537&&actors[1].walk_dest_x==10&&actors[1].walk_dest_y==15);
 /* Maniac v1 selects player by VAR_EGO; other games use VAR42..43. */
 ctx.flags[0]=0xa0;vars[0]=1;vars[42]=2;vars[43]=3;q.version=1;q.value=15;q.request_id=3;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_MANIAC,&result)==ACTOR_LOGIC_CHANGED);
 assert(actors[1].walk_dest_box==255);
 q.request_id=4;
 assert(actor_geometry_walk(&state,&ctx,&q,&resource,verify,NULL,vars,44,ACTOR_GAME_OTHER,&result)==ACTOR_LOGIC_CHANGED);
 assert(actors[1].walk_dest_box==0);
 puts("actor geometry context tests passed");
}
