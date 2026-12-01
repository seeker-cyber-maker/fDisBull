/* Authored normalized v1/v2 walkboxes, no target assets or guest. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "overlay/target/scumm/actor_geometry.h"
typedef struct RoomProof {const uint8_t *bytes;size_t size;} RoomProof;
static bool verify_room(const uint8_t *bytes,size_t size,const char *hash,void *context) {
    const RoomProof *proof=context;
    return size==proof->size && memcmp(bytes,proof->bytes,size)==0 && hash[0]=='c' && hash[63]=='c';
}
int main(void) {
    bool player=false;ActorGeometryPlayerContext context={.game=ACTOR_GAME_MANIAC,.ego_known=true,.ego=1,
                                                            .range_known=true,.range_first=2,.range_last=3};
    assert(actor_geometry_is_player(1,1,&context,&player)==ACTOR_GEOMETRY_OK && player);
    assert(actor_geometry_is_player(1,2,&context,&player)==ACTOR_GEOMETRY_OK && !player);
    assert(actor_geometry_is_player(2,1,&context,&player)==ACTOR_GEOMETRY_OK && !player);
    assert(actor_geometry_is_player(2,2,&context,&player)==ACTOR_GEOMETRY_OK && player);
    context.game=ACTOR_GAME_UNKNOWN;
    assert(actor_geometry_is_player(1,1,&context,&player)==ACTOR_GEOMETRY_CONTEXT_REQUIRED);
    context.range_known=false;
    assert(actor_geometry_is_player(2,1,&context,&player)==ACTOR_GEOMETRY_CONTEXT_REQUIRED);
    ActorGeometryRequest q={0};ActorGeometryResult out={0},old;ActorGeometryCatalog c={0};
    q.version=2;q.dialect=ACTOR_LOGIC_CLASSIC;q.source.kind=3;q.source.source_id=7;q.request_id=1;
    memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);
    memset(q.room_sha256,'c',64);memcpy(c.room_sha256,q.room_sha256,65);
    q.room=c.room=4;q.room_generation=c.room_generation=2;q.box_count=c.count=2;
    ActorGeometryBox boxes[]={{10,20,10,10,20,20,0},{10,20,11,10,20,20,0}};c.boxes=boxes;
    q.input_x=15;q.input_y=9;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK);
    assert(out.x==15 && out.y==11 && out.box==1); /* tiny y-gap rounds distance to zero */
    boxes[1]=(ActorGeometryBox){22,32,10,22,32,20,0};q.input_x=21;q.input_y=15;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==1 && out.x==22); /* distance tie */
    boxes[0]=(ActorGeometryBox){10,20,0,20,30,10,0};c.count=q.box_count=1;q.input_x=0;q.input_y=5;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.x==15 && out.y==5 && out.box==0);
    boxes[0]=(ActorGeometryBox){10,20,10,10,20,20,0xa0};q.input_x=15;q.input_y=15;old=out;
    c.player_context_known=false;assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_CONTEXT_REQUIRED);
    assert(memcmp(&old,&out,sizeof out)==0);
    c.player_context_known=true;c.is_player=true;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==255 && out.x==15);
    c.is_player=false;assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==0);
    boxes[0].flags=0x80;assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==255);
    boxes[0].flags=0;q.input_x=275;q.input_y=15;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==255 && out.x==275); /* 255 cutoff */
    q.input_x=274;assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==0 && out.x==20);
    c.count=q.box_count=0;c.boxes=NULL;q.input_x=-50;q.input_y=300;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_OK && out.box==255 && out.x==-50 && out.y==300);
    c.count=q.box_count=1;c.boxes=boxes;boxes[0].uy=21;old=out;
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_INVALID && memcmp(&old,&out,sizeof out)==0);
    boxes[0].uy=10;c.room_sha256[0]='d';
    assert(actor_geometry_adjust(&q,&c,&out)==ACTOR_GEOMETRY_INVALID && memcmp(&old,&out,sizeof out)==0);
    /* The local provider derives the reply itself before committing intent. */
    ActorLogicActor actors[2]={{0}};actors[1].room=4;actors[1].generation=7;
    ActorLogicState s={.actors=actors,.actor_count=2,.room_context_known=true,.current_room=4,
       .reset_epoch=3,.room_generation=2,.geometry_max_x=255,.geometry_max_y=255,.box_count=1};
    memset(s.room_sha256,'c',64);ActorLogicRequest walk={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,
       .op=ACTOR_LOGIC_WALK,.actor_id=1,.value=15,.extra=15,.request_id=1,.reset_epoch=3};
    walk.source=q.source;ActorLogicResult event={0};
    assert(actor_logic_apply(&s,&walk,&event)==ACTOR_LOGIC_PENDING && s.geometry_pending);
    c.room_sha256[0]='c';boxes[0]=(ActorGeometryBox){10,20,10,10,20,20,0};
    uint8_t bound_room[39]={0};bound_room[0]=39;bound_room[21]=28;bound_room[28]=1;
    const uint8_t bound_box[8]={10,20,10,20,10,20,0,0};memcpy(bound_room+29,bound_box,8);
    RoomProof bound_proof={bound_room,sizeof bound_room};uint8_t current_flags[1]={0};
    assert(actor_geometry_commit_room(&s,bound_room,sizeof bound_room,verify_room,&bound_proof,current_flags,1,NULL,&event)==ACTOR_LOGIC_CHANGED);
    assert(actors[1].walk_dest_x==15 && actors[1].walk_dest_y==15 && actors[1].walk_dest_box==0 &&
           actors[1].moving==3 && event.followup_pending && !s.geometry_pending);
    assert(actor_geometry_commit_room(&s,bound_room,sizeof bound_room,verify_room,&bound_proof,current_flags,1,NULL,&event)==ACTOR_LOGIC_INVALID); /* duplicate */
    /* Complete bounded normalization from an admitted authored room. */
    uint8_t room[39]={0};room[0]=39;room[21]=28;room[28]=1;
    const uint8_t packed[8]={10,20,10,20,10,20,0,0};memcpy(room+29,packed,8);
    uint8_t immutable[39];memcpy(immutable,room,sizeof room);RoomProof proof={immutable,sizeof immutable};
    ActorGeometryBox decoded[1]={{0}};ActorGeometryCatalog normalized={0};
    ActorGeometryRequest request=s.geometry_request;request.box_count=1; /* same source-bound room */
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,NULL,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_OK);
    assert(decoded[0].ulx==10 && decoded[0].urx==20 && decoded[0].uy==10 && decoded[0].ly==20);
    assert(actor_geometry_adjust(&request,&normalized,&out)==ACTOR_GEOMETRY_OK);
    current_flags[0]=0xa0; /* mutable flag snapshot overrides original room flag byte */
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,NULL,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_CONTEXT_REQUIRED);
    ActorGeometryPlayerContext pc={.game=ACTOR_GAME_OTHER,.range_known=true,.range_first=2,.range_last=3};
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,&pc,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_OK && decoded[0].flags==0xa0);
    assert(actor_geometry_adjust(&request,&normalized,&out)==ACTOR_GEOMETRY_OK && out.box==0);
    pc.range_first=1;pc.range_last=1;
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,&pc,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_OK);
    assert(actor_geometry_adjust(&request,&normalized,&out)==ACTOR_GEOMETRY_OK && out.box==255);
    current_flags[0]=0;
    old=out;ActorGeometryBox saved=decoded[0];
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,NULL,
                                    decoded,0,&normalized)==ACTOR_GEOMETRY_CAPACITY);
    assert(memcmp(&saved,&decoded[0],sizeof saved)==0);
    room[30]=21; /* tampering is rejected by the bound full-resource verifier */
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,NULL,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_INVALID);
    memcpy(room,immutable,sizeof room);room[37]=254;memcpy(immutable,room,sizeof room);
    assert(actor_geometry_from_room(&request,room,sizeof room,verify_room,&proof,current_flags,1,NULL,
                                    decoded,1,&normalized)==ACTOR_GEOMETRY_INVALID); /* routing extent */
    ActorLogicActor outside_actors[2]={{0}};outside_actors[1].room=4;
    ActorLogicState outside={.actors=outside_actors,.actor_count=2,.room_context_known=true,.current_room=4,
       .reset_epoch=3,.room_generation=2,.geometry_max_x=255,.geometry_max_y=255,.box_count=0};
    memset(outside.room_sha256,'c',64);walk.value=-50;walk.extra=300;walk.request_id=2;
    assert(actor_logic_apply(&outside,&walk,&event)==ACTOR_LOGIC_PENDING);
    uint8_t empty_room[29]={0};empty_room[0]=29;empty_room[21]=28;
    RoomProof empty_proof={empty_room,sizeof empty_room};
    assert(actor_geometry_from_room(&outside.geometry_request,empty_room,sizeof empty_room,verify_room,
                                    &empty_proof,NULL,0,NULL,NULL,0,&normalized)==ACTOR_GEOMETRY_OK);
    assert(actor_geometry_commit_room(&outside,empty_room,sizeof empty_room,verify_room,&empty_proof,NULL,0,NULL,&event)==ACTOR_LOGIC_CHANGED);
    assert(outside_actors[1].walk_dest_x==-50 && outside_actors[1].walk_dest_y==300 &&
           outside_actors[1].walk_dest_box==255 && event.followup_pending);
    puts("actor geometry: ok");return 0;
}
