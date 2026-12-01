/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_time_logic.h"
#include <limits.h>
#include <stdio.h>
#include <string.h>

static int bad;
static void check(int ok, const char *label) {
    if (!ok) { fprintf(stderr, "FAIL %s\n", label); ++bad; }
}
static FullTimeRequest request_for(const FullTimeState *s) {
    FullTimeRequest q;
    memset(&q, 0, sizeof(q));
    q.version=s->version; q.dialect=s->dialect; q.identity=s->identity;
    return q;
}
int main(void) {
    FullTimeIdentity id={4,9,UINT64_C(0x100000011)}; FullTimeState s;
    check(full_time_state_init(&s,0,0,FULL_TIME_RUNNING,0,id)==FULL_TIME_OK,"init v0");
    FullTimeRequest q=request_for(&s); FullTimeResult r;
    q.encoding=FULL_TIME_DELAY_COMPLEMENT24; q.raw24=0xFFFFFE;
    r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==1&&s.status==FULL_TIME_PAUSED&&!r.delta.resume_eligible,"complement raw maps to remaining 1");
    q.elapsed_amount=1; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_PAUSED&&!r.delta.resume_eligible,"exact zero remains paused");
    q.elapsed_amount=1; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_RUNNING&&r.delta.resume_eligible,"next decrement wakes and clamps");

    q=request_for(&s); q.encoding=FULL_TIME_DELAY_COMPLEMENT24; q.raw24=0xFFFFFF;
    r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_PAUSED,"complement max still pauses at zero");
    q.elapsed_amount=1; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.status==FULL_TIME_RUNNING&&s.delay==0,"zero delay wakes on first positive decrement");

    check(full_time_state_init(&s,2,0,FULL_TIME_RUNNING,0,id)==FULL_TIME_OK,"init v2");
    q=request_for(&s); q.encoding=FULL_TIME_DELAY_VARIABLE; q.resolved_value=-2;
    r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==-2&&s.status==FULL_TIME_PAUSED,"signed variable delay preserved");
    q.elapsed_amount=1; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.status==FULL_TIME_RUNNING&&s.delay==0,"negative variable wakes on decrement");

    check(full_time_state_init(&s,1,0,FULL_TIME_PAUSED,8,id)==FULL_TIME_OK,"paused init");
    q=request_for(&s); q.elapsed_amount=3; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==5&&s.status==FULL_TIME_PAUSED,"paused countdown amount applied");
    check(full_time_state_init(&s,1,0,FULL_TIME_FROZEN,8,id)==FULL_TIME_OK,"frozen init");
    q=request_for(&s); q.elapsed_amount=9; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==8&&s.status==FULL_TIME_FROZEN&&!r.delta.resume_eligible,"frozen slots do not decrement");

    q=request_for(&s); q.identity.slot_generation++; q.elapsed_amount=1;
    FullTimeState before=s; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_STALE_SLOT&&memcmp(&before,&s,sizeof(s))==0,"stale generation rejects atomically");
    q=request_for(&s); q.identity.slot_generation=UINT64_C(0x11); q.elapsed_amount=1; before=s; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_STALE_SLOT&&memcmp(&before,&s,sizeof(s))==0,"generation high bits remain significant");
    q=request_for(&s); q.elapsed_amount=-1; before=s; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_BAD_ARGUMENT&&memcmp(&before,&s,sizeof(s))==0,"negative elapsed amount rejects atomically");

    check(full_time_state_init(&s,2,0,FULL_TIME_PAUSED,INT32_MIN,id)==FULL_TIME_OK,"underflow init");
    q=request_for(&s); q.elapsed_amount=1; before=s; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OVERFLOW&&memcmp(&before,&s,sizeof(s))==0,"underflow rejects atomically");
    q=request_for(&s); q.elapsed_amount=0; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_RUNNING,"zero decrement wakes already-negative delay");
    check(full_time_state_init(&s,2,0,FULL_TIME_PAUSED,0,id)==FULL_TIME_OK,"zero-delay paused init");
    q=request_for(&s); q.elapsed_amount=0; r=full_time_decrease_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_PAUSED,"zero decrement leaves zero delay paused");

    check(full_time_state_init(&s,2,0,FULL_TIME_RUNNING,0,id)==FULL_TIME_OK,"running before variable zero");
    q=request_for(&s); q.encoding=FULL_TIME_DELAY_VARIABLE; q.resolved_value=0;
    before=s; r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_OK&&s.delay==0&&s.status==FULL_TIME_PAUSED,"variable zero still pauses");
    check(full_time_state_init(&s,0,0,FULL_TIME_RUNNING,0,id)==FULL_TIME_OK,"reinit v0");
    q=request_for(&s); q.encoding=FULL_TIME_DELAY_VARIABLE; q.resolved_value=5; before=s;
    r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_BAD_ENCODING&&memcmp(&before,&s,sizeof(s))==0,"v0 variable delay rejected");
    q=request_for(&s); q.encoding=FULL_TIME_DELAY_COMPLEMENT24; q.raw24=0x1000000; before=s;
    r=full_time_set_delay(&s,&q);
    check(r.code==FULL_TIME_BAD_ENCODING&&memcmp(&before,&s,sizeof(s))==0,"wide raw delay rejected atomically");

    check(full_time_state_init(&s,3,0,FULL_TIME_RUNNING,0,id)==FULL_TIME_BAD_PROFILE,"unsupported version rejected");
    printf("full time logic cases failures=%d\n",bad);
    return bad?1:0;
}
