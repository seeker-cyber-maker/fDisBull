/* Portable full-actor catalog/snapshot/dispatch fixtures; no guest. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "overlay/target/scumm/full_actor.h"

int main(void) {
    FullActorEntry entries[3]={{.id=0},{.id=1},{.id=2}};
    entries[1].actor.room=1;entries[1].actor.x=3;entries[1].actor.y=4;entries[1].actor.talk_color=7;
    FullActorConfig c={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.game=FULL_ACTOR_MANIAC,
       .count=3,.entries=entries,.room_known=true,.current_room=2,.ego_known=true,.ego_actor=1,
       .default_talk_color=9,.ego_positioned=false};memset(c.catalog_sha256,'b',64);
    ActorLogicActor current[3]={{0}},initial[3]={{0}},current_before[3];FullActor a={0},before=a;
    entries[2].id=1;memcpy(current_before,current,sizeof current);
    assert(!full_actor_init(&a,&c,current,initial,3));
    assert(memcmp(&before,&a,sizeof a)==0 && memcmp(current_before,current,sizeof current)==0);
    entries[2].id=2;assert(full_actor_init(&a,&c,current,initial,3));
    assert(current[1].x==3 && current[1].talk_color==7 && a.state.default_talk_color==9);
    FullActorRequest request={.source_size=20};request.actor.version=2;request.actor.dialect=ACTOR_LOGIC_CLASSIC;
    request.actor.actor_id=1;request.actor.op=ACTOR_LOGIC_WALK;request.actor.value=10;request.actor.extra=20;
    request.actor.source.kind=3;request.actor.source.source_id=99;request.actor.source.pc=4;
    request.actor.source.slot=2;request.actor.source.slot_generation=11;
    memset(request.actor.source.code_sha256,'a',64);memset(request.actor.source.catalog_sha256,'b',64);
    ActorLogicResult result={0};assert(full_actor_apply(&a,&request,&result)==ACTOR_LOGIC_CHANGED);
    assert(current[1].x==10 && current[1].y==20 && result.source.slot==2 && result.source.slot_generation==11);
    assert(full_actor_snapshot_size(&a)==132);uint8_t snapshot[132],sentinel[132];
    memset(snapshot,0xa5,sizeof snapshot);memcpy(sentinel,snapshot,sizeof snapshot);
    assert(!full_actor_snapshot_encode(&a,snapshot,sizeof snapshot-1) && memcmp(snapshot,sentinel,sizeof snapshot)==0);
    assert(full_actor_snapshot_encode(&a,snapshot,sizeof snapshot));
    assert(snapshot[0]==1 && snapshot[1]==2 && snapshot[2]==0 && snapshot[3]==3 && snapshot[4]==0 &&
           snapshot[5]==1 && snapshot[6]==2 && snapshot[7]==1 && snapshot[8]==1 && snapshot[9]==0 &&
           snapshot[10]==9 && snapshot[11]==0);
    /* Actor #1 begins after the 12-byte header and first 40-byte record. */
    assert(snapshot[52]==1 && snapshot[53]==0 && snapshot[59]==10 && snapshot[60]==0 && snapshot[61]==20);
    before=a;ActorLogicResult old=result;request.actor.source.catalog_sha256[0]='f';
    assert(full_actor_apply(&a,&request,&result)==ACTOR_LOGIC_INVALID && memcmp(&result,&old,sizeof result)==0);
    assert(current[1].x==10 && a.state.reset_epoch==before.state.reset_epoch);
    assert(full_actor_reset(&a,5));assert(current[1].x==3 && current[1].y==4 && current[1].talk_color==7);
    assert(a.state.default_talk_color==9 && a.state.reset_epoch==5);
    assert(!full_actor_reset(&a,5));
    puts("full actor: ok");return 0;
}
