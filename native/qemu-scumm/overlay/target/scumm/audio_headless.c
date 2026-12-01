/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "audio_headless.h"
#include <string.h>

static bool valid_hash(const char *h) {
    if (!h || h[64]) return false;
    for (unsigned i=0;i<64;i++)
        if (!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f'))) return false;
    return true;
}

static bool same_profile(const AudioHeadlessNativeConfig *n,
                         const AudioHeadlessAdapter *a) {
    return n && a && n->config_known==1 && n->midi_queue_known==1 &&
        n->midi_queue_empty==1 && n->module_identity &&
        n->module_identity == a->module_identity &&
        n->config_generation == a->config_generation &&
        n->cd == AUDIO_HEADLESS_BACKEND_ABSENT &&
        n->mixer == AUDIO_HEADLESS_BACKEND_ABSENT &&
        n->midi == AUDIO_HEADLESS_BACKEND_ABSENT &&
        n->music_engine == AUDIO_HEADLESS_BACKEND_ABSENT;
}

static bool quiet_state(const AudioLogicState *s) {
    return s && !s->external_uncertain && !s->cd_sound &&
        !s->music_timer && !s->replacement_start && s->queue_pos <= 10;
}

static bool resource_binding(const AudioHeadlessAdapter *a) {
    return a && a->resources && a->resources->initialized &&
        a->resources->version == a->audio->version &&
        a->resources->dialect == (unsigned)a->audio->dialect &&
        a->resources->reset_epoch == a->audio->reset_epoch &&
        a->resources->catalog.reset_epoch == a->audio->reset_epoch &&
        !memcmp(a->resources->catalog_sha256, a->catalog_sha256, 65);
}

static AudioHeadlessGate current_binding(const AudioHeadlessAdapter *a,
                                         const AudioHeadlessNativeConfig *n) {
    if (!a || !a->initialized || !same_profile(n, a))
        return AUDIO_HEADLESS_BAD_PROFILE;
    if (!a->audio || a->audio->dialect != ACTOR_LOGIC_CLASSIC ||
        a->audio->version > 2)
        return AUDIO_HEADLESS_BAD_STATE;
    if (!quiet_state(a->audio) || a->audio->generation != a->bound_audio_generation ||
        a->audio->reset_epoch != a->reset_epoch)
        return AUDIO_HEADLESS_STALE_BINDING;
    if (!resource_binding(a)) return AUDIO_HEADLESS_BAD_RESOURCE_CONTEXT;
    return AUDIO_HEADLESS_READY;
}

static bool request_binding(const AudioHeadlessAdapter *a,
                            const AudioLogicRequest *q) {
    return a && q && !memcmp(q->source.catalog_sha256,a->catalog_sha256,65);
}

AudioHeadlessGate audio_headless_bind(AudioHeadlessAdapter *a,
    const AudioHeadlessNativeConfig *n, AudioLogicState *audio,
    const AudioLogicState *initial_audio, const char catalog_sha256[65],
    FullResourceRuntime *resources, int32_t *vars, size_t variable_count) {
    if (!a || !n || !audio || !initial_audio || !catalog_sha256 || !resources ||
        n->config_known!=1 || n->midi_queue_known!=1 || n->midi_queue_empty!=1 ||
        !n->module_identity || !vars || !same_profile(n, &(AudioHeadlessAdapter){
            .module_identity=n->module_identity,.config_generation=n->config_generation}) ||
        audio->dialect != ACTOR_LOGIC_CLASSIC ||
        audio->version > 2 || !quiet_state(audio) ||
        !valid_hash(catalog_sha256) || !resources->initialized ||
        (audio->version == 1 && variable_count < 38) ||
        (audio->version == 2 && variable_count < 38) ||
        initial_audio->version != audio->version || initial_audio->dialect != audio->dialect ||
        !quiet_state(initial_audio) ||
        resources->version != audio->version ||
        resources->dialect != (unsigned)audio->dialect ||
        resources->reset_epoch != audio->reset_epoch ||
        resources->catalog.reset_epoch != audio->reset_epoch ||
        memcmp(resources->catalog_sha256, catalog_sha256, 65))
        return AUDIO_HEADLESS_BAD_PROFILE;
    memset(a, 0, sizeof *a);
    a->audio=audio;a->initial_audio=initial_audio;a->resources=resources;a->variables=vars;
    a->variable_count=variable_count;a->module_identity=n->module_identity;
    a->config_generation=n->config_generation;
    a->bound_audio_generation=audio->generation;
    a->reset_epoch=audio->reset_epoch;
    memcpy(a->catalog_sha256,catalog_sha256,65);
    a->initialized=1;
    return AUDIO_HEADLESS_READY;
}

typedef struct HeadlessCall {
    AudioHeadlessAdapter *adapter;
    const AudioHeadlessNativeConfig *native;
} HeadlessCall;

static AudioDeviceResult execute_absent_device(const AudioDeviceCommand *cmd,
                                               void *opaque) {
    HeadlessCall *call=opaque;
    if (!cmd || !call || current_binding(call->adapter, call->native) != AUDIO_HEADLESS_READY ||
        !quiet_state(call->adapter->audio) ||
        (cmd->action != AUDIO_DEVICE_STOP_ID && cmd->action != AUDIO_DEVICE_STOP_ALL))
        return AUDIO_DEVICE_PARTIAL_UNKNOWN;
    /* The source calls the device stop methods, but this admitted profile has
     * no CD, mixer, MIDI, or music engine object to receive those calls. */
    return AUDIO_DEVICE_APPLIED;
}

AudioHeadlessGate audio_headless_apply(AudioHeadlessAdapter *a,
    const AudioHeadlessNativeConfig *n, const AudioLogicRequest *q,
    AudioLogicResult *out) {
    AudioHeadlessGate g=current_binding(a,n);
    if (g != AUDIO_HEADLESS_READY) return g;
    if (!q || !out || !request_binding(a,q) || q->dialect != ACTOR_LOGIC_CLASSIC ||
        q->version != a->audio->version)
        return AUDIO_HEADLESS_BAD_STATE;
    AudioLogicResult r=audio_logic_apply(a->audio,q,a->variables,
        a->variable_count,execute_absent_device,&(HeadlessCall){a,n});
    *out=r;
    if (r.status == AUDIO_APPLIED) {
        a->bound_audio_generation=a->audio->generation;
        return AUDIO_HEADLESS_READY;
    }
    if (r.status == AUDIO_EXTERNAL_UNCERTAIN) return AUDIO_HEADLESS_STALE_BINDING;
    return r.status == AUDIO_INVALID ? AUDIO_HEADLESS_BAD_STATE : AUDIO_HEADLESS_READY;
}

static bool verify_internal_observation(const AudioObservation *o, void *opaque) {
    HeadlessCall *call=opaque;
    return o && call && current_binding(call->adapter,call->native)==AUDIO_HEADLESS_READY &&
        o->observation_generation==call->adapter->config_generation &&
        o->cd_known && !o->cd_running && o->mixer_known && !o->mixer_active &&
        o->midi_known && !o->midi_contains && o->music_engine_known &&
        !o->music_engine_present;
}

static bool sound_resource_loaded(int32_t sound,uint64_t generation,
                                 bool *loaded,void *opaque) {
    HeadlessCall *call=opaque;
    if (!loaded || !call || current_binding(call->adapter,call->native)!=AUDIO_HEADLESS_READY)
        return false;
    FullResourceRuntime *r=call->adapter->resources;
    FullResourceCatalog *c=&r->catalog;
    if (!c->bounds_known[FULL_RESOURCE_SOUND])
        return false;
    if (sound < 0 || (uint32_t)sound >= c->resource_count[FULL_RESOURCE_SOUND]) {
        *loaded=false;
        return true;
    }
    for (size_t i=0;i<c->entry_count;i++) {
        FullResourceEntry *e=&c->entries[i];
        if (e->kind==FULL_RESOURCE_SOUND && e->id==sound) {
            if (e->identity.generation != generation) return false;
            *loaded=e->backing==FULL_RESOURCE_BACKING_AVAILABLE && e->resident;
            return true;
        }
    }
    if (!c->entries_complete[FULL_RESOURCE_SOUND]) return false;
    *loaded=false;
    return true;
}

AudioHeadlessGate audio_headless_query(AudioHeadlessAdapter *a,
    const AudioHeadlessNativeConfig *n, const AudioLogicRequest *q,
    AudioLogicResult *out) {
    AudioHeadlessGate g=current_binding(a,n);
    if (g != AUDIO_HEADLESS_READY) return g;
    if (!q || !out || !request_binding(a,q) || q->dialect != ACTOR_LOGIC_CLASSIC ||
        q->version != a->audio->version)
        return AUDIO_HEADLESS_BAD_STATE;
    AudioObservation o={.request=*q,.observation_generation=a->config_generation,
        .cd_known=true,.mixer_known=true,.midi_known=true,
        .music_engine_known=true,.music_engine_present=false};
    bool count_known=a->resources->catalog.bounds_known[FULL_RESOURCE_SOUND];
    uint32_t count=a->resources->catalog.resource_count[FULL_RESOURCE_SOUND];
    *out=audio_logic_query(a->audio,q,&o,verify_internal_observation,
        count_known,count,sound_resource_loaded,&(HeadlessCall){a,n});
    /* The portable helper leaves negative IDs pending. In the pinned engine a
     * negative int may narrow through ResId to a valid loaded resource, so do
     * not infer resource absence. After CD, mixer, and queue checks, however,
     * this admitted profile has no music engine and the final source result is
     * zero regardless of that resource's residency. */
    if (q->sound < 0 && count_known && out->status == AUDIO_PENDING_RESOURCE) {
        out->status=AUDIO_VALUE;
        out->value=0;
    }
    return out->status == AUDIO_INVALID ? AUDIO_HEADLESS_BAD_STATE : AUDIO_HEADLESS_READY;
}

AudioHeadlessGate audio_headless_reset(AudioHeadlessAdapter *a,
    const AudioHeadlessNativeConfig *n,uint64_t epoch) {
    if (!a || !a->initialized || !same_profile(n,a)) return AUDIO_HEADLESS_BAD_PROFILE;
    if (!a->resources || !a->resources->initialized || !a->audio || !a->initial_audio ||
        a->audio->generation != a->bound_audio_generation ||
        a->audio->reset_epoch != a->reset_epoch ||
        a->resources->version != a->audio->version ||
        a->resources->dialect != (unsigned)a->audio->dialect ||
        memcmp(a->resources->catalog_sha256,a->catalog_sha256,65) ||
        a->resources->reset_epoch != epoch ||
        a->resources->catalog.reset_epoch != epoch ||
        !audio_logic_reset(a->audio,a->initial_audio,epoch))
        return AUDIO_HEADLESS_BAD_RESOURCE_CONTEXT;
    a->bound_audio_generation=a->audio->generation;
    a->reset_epoch=epoch;
    return a->audio->external_uncertain ? AUDIO_HEADLESS_STALE_BINDING : AUDIO_HEADLESS_READY;
}
