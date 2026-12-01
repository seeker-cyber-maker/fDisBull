/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_costume_decode.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static uint8_t expected[128];
static bool verify(const uint8_t *p,size_t n,const char *hash) {
    return n==sizeof expected && hash[0]=='c' && !memcmp(p,expected,n);
}
int main(void) {
    ActorLogicActor actors[2]={{0}};ActorLogicState state={.actors=actors,.actor_count=2,.reset_epoch=7};
    ActorCostumeData data[2]={{0}};actors[1].generation=9;actors[1].costume=5;actors[1].facing=270;
    ActorCostumeDecodeRequest q={.reset_epoch=7,.actor_generation=9,.resource_generation=4,
        .actor_id=1,.costume_id=5,.facing=270,.usemask=0xffff,.version=2,.frame=0,.old_bundle_no_new_costumes=true};
    q.source.kind=3;q.source.source_id=3;q.source.slot=2;q.source.slot_generation=11;
    memset(q.source.code_sha256,'a',64);memset(q.source.catalog_sha256,'b',64);memset(q.resource_sha256,'c',64);
    /* Old bundle 0x58: table R+41, command base R+60, two channels. */
    expected[0]=128;expected[4]=3;expected[5]=0x58;expected[7]=60;expected[41]=70;
    expected[62]=0x11;expected[70]=0;expected[71]=0xc0;expected[72]=2;expected[73]=0x82;expected[74]=255;
    ActorCostumeDecodeResult r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_OK && r.animation==0 && r.channel_mask==0xc000);
    assert(r.after.current[0]==0x8002 && r.after.start[0]==2 && r.after.end[0]==4 && r.after.frame[0]==0);
    assert(r.after.current[1]==65535 && r.after.start[1]==0 && data[1].current[0]==0);
    q.usemask=0x4000;ActorCostumeDecodeResult partial=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(partial.status==ACD_OK && partial.after.current[0]==0 && partial.after.current[1]==65535);
    /* An unselected channel consumes its extra byte, but never dereferences
     * its command index. The following 0xff channel consumes no extra. */
    expected[72]=250;partial=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(partial.status==ACD_OK && partial.after.current[1]==65535);
    expected[72]=2;
    q.usemask=0xffff;
    ActorCostumeDecodeRequest stale=q;stale.source.slot_generation++;
    assert(!actor_costume_decode_commit(&r,&stale,&state,data,2,expected,sizeof expected,verify));
    ActorCostumeDecodeResult tampered=r;tampered.after.end[0]=99;
    assert(!actor_costume_decode_commit(&tampered,&q,&state,data,2,expected,sizeof expected,verify));
    assert(actor_costume_decode_commit(&r,&q,&state,data,2,expected,sizeof expected,verify));
    assert(data[1].end[0]==4 && !actor_costume_decode_commit(&r,&q,&state,data,2,expected,sizeof expected,verify));
    expected[62]=0x79;r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_OK && (r.after.stopped&1));
    data[1].stopped=1;expected[62]=0x7a;r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_OK && !(r.after.stopped&1));
    /* v1 format 0x57 uses R+4 base, R+24 offsets and one-byte mask. */
    memset(expected,0,sizeof expected);memset(data,0,sizeof data);q.version=1;
    expected[0]=128;expected[4]=0;expected[5]=0x57;expected[6]=56;expected[24]=66;
    expected[63]=0x11;expected[70]=0x80;expected[71]=3;expected[72]=1;
    r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_OK && r.channel_mask==0x8000 && r.after.start[0]==3 && r.after.end[0]==4);
    expected[24]=127;expected[70]=0;
    r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_MALFORMED && !memcmp(&r.before,&r.after,sizeof r.before));
    q.frame=1;expected[24]=66;
    r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_NO_ANIMATION && r.animation==4);
    q.frame=65536;r=actor_costume_decode(&q,&data[1],expected,sizeof expected,verify);
    assert(r.status==ACD_NO_ANIMATION && r.animation==262144);
    q.frame=UINT32_MAX;assert(actor_costume_decode(&q,&data[1],expected,sizeof expected,verify).status==ACD_CAPACITY);
    q.frame=1;
    expected[0]=127;
    assert(actor_costume_decode(&q,&data[1],expected,sizeof expected,verify).status==ACD_MALFORMED);
    puts("actor costume decode tests passed");
}
