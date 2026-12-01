/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_snapshot_v2.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    ActorLogicActor rows[4]={{0}};FullActor a={.version=2,.dialect=ACTOR_LOGIC_CLASSIC};
    a.state.actors=rows;a.state.actor_count=4;
    uint16_t values[]={0,255,256,65535};
    for(unsigned i=0;i<4;i++)rows[i].costume=values[i];
    uint8_t v1[172],v2[176],before[176];memset(v2,0xa5,sizeof v2);memcpy(before,v2,sizeof v2);
    assert(full_actor_snapshot_encode(&a,v1,sizeof v1));assert(v1[0]==1);
    assert(actor_snapshot_v2_size(&a)==sizeof v2);
    assert(!actor_snapshot_v2_encode(&a,values,3,v2,sizeof v2));
    assert(!memcmp(v2,before,sizeof v2));
    rows[2].costume=0;assert(!actor_snapshot_v2_encode(&a,values,4,v2,sizeof v2));
    assert(!memcmp(v2,before,sizeof v2));rows[2].costume=256;
    assert(actor_snapshot_v2_encode(&a,values,4,v2,sizeof v2));assert(v2[0]==2);
    for(unsigned i=0;i<4;i++) {
        assert(v2[12+41*i+17]==(uint8_t)values[i]);
        assert(v2[12+41*i+18]==(uint8_t)(values[i]>>8));
        assert(!memcmp(v2+12+41*i,v1+12+40*i,18));
        assert(!memcmp(v2+12+41*i+19,v1+12+40*i+18,22));
    }
    puts("actor snapshot v2 tests passed");
}
