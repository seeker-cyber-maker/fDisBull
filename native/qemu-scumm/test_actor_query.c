/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_query.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    ActorLogicActor a[3] = {{0}};
    ActorLogicState s = {.actors=a,.actor_count=3,.room_context_known=true,.current_room=4};
    int32_t elevation[3]={0,-2,23};
    a[0].x=7; a[0].y=-8; a[1].x=40; a[1].y=9; a[1].room=4;
    a[1].costume=9; a[1].moving=5; a[1].walkbox=6;
    assert(actor_query(&s,2,AQ_X,0,0,elevation,3).value==0);
    assert(actor_query(&s,0,AQ_X,0,0,elevation,3).value==7);
    assert(actor_query(&s,0,AQ_Y,0,0,elevation,3).value==-8);
    assert(actor_query(&s,0,AQ_X,-1,0,elevation,3).status==AQ_VALUE);
    assert(actor_query(&s,0,AQ_X,-1,0,elevation,3).value==0);
    assert(actor_query(&s,0,AQ_Y,256,0,elevation,3).status==AQ_BAD_ACTOR);
    assert(actor_query(&s,2,AQ_X,3,0,elevation,3).status==AQ_NEED_OBJECT);
    assert(actor_query(&s,2,AQ_X,3,0,elevation,3).object_id==3);
    assert(actor_query(&s,2,AQ_ROOM,99,0,elevation,3).value==0);
    assert(actor_query(&s,2,AQ_COSTUME,99,0,elevation,3).status==AQ_BAD_ACTOR);
    assert(actor_query(&s,2,AQ_COSTUME,1,0,elevation,3).value==9);
    assert(actor_query(&s,2,AQ_MOVING,1,0,elevation,3).value==5);
    const uint16_t angles[]={70,71,109,110,251,252,289,290};
    const int expected[]={3,1,1,2,2,0,0,3};
    for (unsigned i=0;i<8;i++) {
        a[1].facing=angles[i];
        assert(actor_query(&s,2,AQ_FACING,1,0,elevation,3).value==expected[i]);
    }
    assert(actor_query(&s,2,AQ_WALKBOX,1,0,elevation,3).value==6);
    s.current_room=5;
    assert(actor_query(&s,2,AQ_WALKBOX,1,0,elevation,3).value==255);
    s.room_context_known=false;
    assert(actor_query(&s,2,AQ_WALKBOX,1,0,elevation,3).status==AQ_NEED_CONTEXT);
    assert(actor_query(&s,2,AQ_ELEVATION,1,0,elevation,3).value==-2);
    ActorQueryResult r=actor_query(&s,2,AQ_SET_ELEVATION,1,254,elevation,3);
    assert(r.status==AQ_UNCHANGED && !a[1].need_redraw);
    r=actor_query(&s,2,AQ_SET_ELEVATION,1,128,elevation,3);
    assert(r.status==AQ_CHANGED && r.before==-2 && r.value==-128 && a[1].need_redraw);
    assert(actor_query(&s,2,AQ_SET_ELEVATION,1,1,elevation,2).status==AQ_NEED_CONTEXT);
    assert(elevation[1]==-128);
    uint8_t snapshot[16];
    const uint8_t expected_bytes[]={3,0,0,0,0,0,0,0,128,255,255,255,23,0,0,0};
    assert(actor_elevation_snapshot_size(3)==sizeof(snapshot));
    assert(!actor_elevation_snapshot_encode(elevation,3,snapshot,15));
    assert(actor_elevation_snapshot_encode(elevation,3,snapshot,sizeof(snapshot)));
    assert(!memcmp(snapshot,expected_bytes,sizeof(snapshot)));
    puts("actor query tests passed");
}
