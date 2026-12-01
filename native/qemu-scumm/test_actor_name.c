/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_name.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    ActorNameEntry entries[2]={{0}},before[2];
    ActorNameSource source={.view_id=3,.resource_kind=2,.resource_id=4,.body_offset=4,.body_size=9};
    memset(source.resource_sha256,'a',64);memset(source.code_sha256,'b',64);
    /* 0xff/4 consumes two payload bytes, including zero; last zero terminates. */
    const uint8_t code[]={0x13,1,0xff,4,0,42,'x',0,0};
    assert(actor_name_set(entries,2,1,2,0,false,&source,code,sizeof(code),0,1)==AN_CHANGED);
    assert(entries[1].size==7 && entries[1].source.view_id==3);
    assert(actor_name_set(entries,2,1,2,0,false,&source,code,sizeof(code),0,1)==AN_UNCHANGED);
    memcpy(before,entries,sizeof(entries));
    assert(actor_name_set(entries,2,1,2,1,false,&source,code,sizeof(code),0,1)==AN_UNSUPPORTED);
    assert(actor_name_set(entries,2,1,2,0,true,&source,code,sizeof(code),0,1)==AN_UNSUPPORTED);
    assert(actor_name_set(entries,2,2,2,0,false,&source,code,sizeof(code),0,1)==AN_BAD_ACTOR);
    const uint8_t truncated[]={0xff,4,0};source.body_size=3;
    assert(actor_name_set(entries,2,1,2,0,false,&source,truncated,sizeof(truncated),0,0)==AN_TRUNCATED);
    assert(!memcmp(before,entries,sizeof(entries)));
    uint8_t snapshot[326];assert(actor_name_snapshot_size(2)==sizeof(snapshot));
    assert(actor_name_snapshot_encode(entries,2,snapshot,sizeof(snapshot)));
    assert(snapshot[0]==2 && snapshot[4]==0 && snapshot[165]==1 && snapshot[166]==3 && snapshot[194]==7);
    assert(snapshot[198]=='a' && snapshot[262]=='b');
    puts("actor name tests passed");
}
