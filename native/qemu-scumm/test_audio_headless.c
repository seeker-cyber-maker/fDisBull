/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/audio_headless.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void source(AudioLogicRequest *q, const char *catalog) {
    q->source.kind=3;q->source.source_id=1;q->source.pc=10;q->source.slot=0;
    q->source.slot_generation=9;
    memset(q->source.code_sha256,'a',64);q->source.code_sha256[64]=0;
    memcpy(q->source.catalog_sha256,catalog,65);
    q->game_hooks_disabled=true;
}
static AudioHeadlessNativeConfig no_devices(const void *identity,uint64_t generation) {
    return (AudioHeadlessNativeConfig){.module_identity=identity,.config_generation=generation,
        .config_known=1,.midi_queue_known=1,.midi_queue_empty=1,
        .cd=AUDIO_HEADLESS_BACKEND_ABSENT,.mixer=AUDIO_HEADLESS_BACKEND_ABSENT,
        .midi=AUDIO_HEADLESS_BACKEND_ABSENT,.music_engine=AUDIO_HEADLESS_BACKEND_ABSENT};
}
static void test_version(unsigned version,const char *catalog_hash,int *module) {
    AudioLogicState state={.version=version,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=2,.generation=1};
    AudioLogicState initial=state;
    FullResourceRuntime resources={.version=version,.dialect=ACTOR_LOGIC_CLASSIC,
        .reset_epoch=2,.initialized=true};
    resources.catalog.reset_epoch=2;memcpy(resources.catalog_sha256,catalog_hash,65);
    int32_t vars[38]={0};vars[14]=91;vars[17]=92;vars[23]=93;
    AudioHeadlessNativeConfig native=no_devices(module,1);AudioHeadlessAdapter adapter={0};
    if(version==1)
        assert(audio_headless_bind(&adapter,&native,&state,&initial,catalog_hash,
            &resources,vars,37)==AUDIO_HEADLESS_BAD_PROFILE);
    assert(audio_headless_bind(&adapter,&native,&state,&initial,catalog_hash,
        &resources,vars,38)==AUDIO_HEADLESS_READY);
    AudioLogicRequest q={.version=version,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=2,
        .state_generation=1,.operation_id=1,.resource_generation=2,
        .op=AUDIO_START_SOUND,.sound=3};source(&q,catalog_hash);AudioLogicResult result;
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_APPLIED&&state.queue_pos==1&&state.queue[0].sound==3);
    if(version==0)assert(vars[14]==91&&vars[17]==92);
    if(version==1)assert(vars[14]==91&&vars[23]==93&&vars[17]==0&&vars[37]==3);
    if(version==2)assert(vars[17]==0&&vars[37]==3&&vars[14]==91&&vars[23]==93);
}
int main(void) {
    const char catalog_hash[65]="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    int module=0;
    FullResourceEntry entry={.kind=FULL_RESOURCE_SOUND,.id=2,
        .identity={.view_id=UINT64_C(1)<<30,.generation=31},
        .backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.size=8};
    FullResourceRuntime resources={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,
        .reset_epoch=7,.initialized=true};
    resources.catalog.entries=&entry;resources.catalog.entry_count=1;
    resources.catalog.bounds_known[FULL_RESOURCE_SOUND]=1;
    resources.catalog.entries_complete[FULL_RESOURCE_SOUND]=1;
    resources.catalog.resource_count[FULL_RESOURCE_SOUND]=8;
    resources.catalog.reset_epoch=7;memcpy(resources.catalog_sha256,catalog_hash,65);
    AudioLogicState state={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=7,.generation=1};
    AudioLogicState initial=state;int32_t vars[38]={0};vars[17]=88;
    AudioHeadlessAdapter adapter={0};AudioHeadlessNativeConfig native=no_devices(&module,4);
    assert(audio_headless_bind(&adapter,&native,&state,&initial,catalog_hash,
        &resources,vars,38)==AUDIO_HEADLESS_READY);

    AudioLogicRequest q={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=7,
        .state_generation=1,.operation_id=1,.resource_generation=31,
        .op=AUDIO_START_SOUND,.sound=2};source(&q,catalog_hash);
    AudioLogicResult result;
    AudioLogicState before=state;q.source.catalog_sha256[0]='c';
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_BAD_STATE);
    assert(!memcmp(&before,&state,sizeof state));q.source.catalog_sha256[0]='b';
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_APPLIED&&state.queue_pos==1&&state.queue[0].sound==2);
    assert(state.last_sound==2&&vars[17]==0&&vars[37]==2);

    q.op=AUDIO_IS_RUNNING;q.operation_id=2;q.state_generation=state.generation;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==1);
    q.op=AUDIO_STOP_SOUND;q.operation_id=3;q.state_generation=state.generation;
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_APPLIED&&state.queue_pos==1&&state.queue[0].sound==0);
    q.op=AUDIO_IS_RUNNING;q.operation_id=4;q.state_generation=state.generation;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);

    entry.resident=0;q.resource_generation=31;q.operation_id=5;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);
    entry.resident=1;q.resource_generation=32;q.operation_id=6;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_PENDING_RESOURCE);
    q.resource_generation=31;q.sound=8;q.operation_id=7;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);
    q.sound=-1;q.operation_id=8;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);
    entry.id=1;q.sound=-65535;q.operation_id=9;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);
    entry.id=2;

    q.op=AUDIO_START_MUSIC;q.operation_id=5;q.state_generation=state.generation;
    q.sound=7;q.resource_generation=31;
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_APPLIED&&state.queue_pos==2&&vars[37]==7&&vars[17]==0);
    q.op=AUDIO_STOP_ALL;q.operation_id=6;q.state_generation=state.generation;
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_APPLIED&&state.queue_pos==0&&state.last_sound==0);

    q.op=AUDIO_IS_RUNNING;q.sound=0;q.operation_id=10;q.state_generation=state.generation;
    assert(audio_headless_query(&adapter,&native,&q,&result)==AUDIO_HEADLESS_READY);
    assert(result.status==AUDIO_VALUE&&result.value==0);
    native.mixer=AUDIO_HEADLESS_BACKEND_PRESENT_IDLE;
    q.op=AUDIO_STOP_ALL;q.operation_id=8;q.state_generation=state.generation;
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_BAD_PROFILE);
    native=no_devices(&module,5);
    assert(audio_headless_apply(&adapter,&native,&q,&result)==AUDIO_HEADLESS_BAD_PROFILE);

    AudioLogicState bad={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=7,
        .generation=1,.cd_sound=1};
    AudioHeadlessAdapter rejected={0};
    assert(audio_headless_bind(&rejected,&native,&bad,&bad,catalog_hash,
        &resources,vars,38)==AUDIO_HEADLESS_BAD_PROFILE);
    bad.cd_sound=0;bad.external_uncertain=true;
    assert(audio_headless_bind(&rejected,&native,&bad,&bad,catalog_hash,
        &resources,vars,38)==AUDIO_HEADLESS_BAD_PROFILE);
    assert(audio_headless_bind(&rejected,&native,&state,&initial,catalog_hash,
        &resources,vars,37)==AUDIO_HEADLESS_BAD_PROFILE);
    test_version(0,catalog_hash,&module);
    test_version(1,catalog_hash,&module);

    /* A previously latched external uncertainty survives the coordinated reset. */
    native=no_devices(&module,4);
    state.external_uncertain=true;resources.reset_epoch=8;resources.catalog.reset_epoch=8;
    assert(audio_headless_reset(&adapter,&native,8)==AUDIO_HEADLESS_STALE_BINDING);
    assert(state.reset_epoch==8&&state.external_uncertain);
    puts("audio headless tests passed");
}
