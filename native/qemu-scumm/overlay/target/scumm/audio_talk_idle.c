/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "audio_talk_idle.h"
#include <string.h>
/* sound.cpp:927-940 and actor.cpp:3545-3552, pinned 38af1883. */
static bool same_source(const ActorLogicSource *a,const ActorLogicSource *b){return a->kind==b->kind&&a->source_id==b->source_id&&a->pc==b->pc&&a->slot==b->slot&&a->slot_generation==b->slot_generation&&!memcmp(a->code_sha256,b->code_sha256,65)&&!memcmp(a->catalog_sha256,b->catalog_sha256,65);}
static bool same_state(const AudioTalkState *a,const AudioTalkState *b){return a->epoch==b->epoch&&a->generation==b->generation&&a->digi_mode==b->digi_mode&&a->handle_state==b->handle_state;}
AudioTalkStatus audio_talk_idle_plan(const AudioTalkState *s,const AudioHeadlessAdapter *a,const AudioHeadlessNativeConfig *n,const AudioTalkRequest *q,AudioTalkVerify verify,void *opaque,AudioTalkPlan *out){
 if(!s||!a||!n||!q||!verify||!out)return AUDIO_TALK_INVALID;
 if(!a->initialized||!a->audio||!a->resources||!a->resources->initialized||a->audio->version>2||a->audio->dialect!=ACTOR_LOGIC_CLASSIC)return AUDIO_TALK_INVALID;
 if(n->config_known!=1||n->midi_queue_known!=1||n->midi_queue_empty!=1||!n->module_identity||n->module_identity!=a->module_identity||n->config_generation!=a->config_generation||n->cd!=AUDIO_HEADLESS_BACKEND_ABSENT||n->mixer!=AUDIO_HEADLESS_BACKEND_ABSENT||n->midi!=AUDIO_HEADLESS_BACKEND_ABSENT||n->music_engine!=AUDIO_HEADLESS_BACKEND_ABSENT)return AUDIO_TALK_NEEDS_BACKEND;
 if(s->epoch!=q->epoch||s->generation!=q->speech_generation||a->audio->reset_epoch!=q->epoch||a->reset_epoch!=q->epoch||a->audio->generation!=q->audio_generation||a->bound_audio_generation!=q->audio_generation||n->config_generation!=q->config_generation||a->resources->reset_epoch!=q->epoch||a->resources->catalog.reset_epoch!=q->epoch||a->resources->version!=a->audio->version||a->resources->dialect!=(unsigned)a->audio->dialect||memcmp(a->catalog_sha256,q->source.catalog_sha256,65)||memcmp(a->catalog_sha256,a->resources->catalog_sha256,65)||!verify(q,opaque))return AUDIO_TALK_STALE;
 if(a->audio->external_uncertain||s->digi_mode!=0||s->handle_state!=1)return AUDIO_TALK_NEEDS_SPEECH;
 if(s->generation==UINT64_MAX)return AUDIO_TALK_CAPACITY;
 AudioTalkPlan p={.request=*q,.before=*s,.after=*s};p.after.digi_mode=0;p.after.generation++;*out=p;return AUDIO_TALK_READY;
}
AudioTalkStatus audio_talk_idle_commit(AudioTalkState *s,const AudioHeadlessAdapter *a,const AudioHeadlessNativeConfig *n,const AudioTalkRequest *q,AudioTalkVerify verify,void *opaque,const AudioTalkPlan *p){
 if(!p||!q||!same_source(&p->request.source,&q->source)||p->request.epoch!=q->epoch||p->request.speech_generation!=q->speech_generation||p->request.audio_generation!=q->audio_generation||p->request.config_generation!=q->config_generation)return AUDIO_TALK_INVALID;
 AudioTalkPlan fresh;AudioTalkStatus st=audio_talk_idle_plan(s,a,n,q,verify,opaque,&fresh);if(st!=AUDIO_TALK_READY)return st;
 if(!same_state(&fresh.before,&p->before)||!same_state(&fresh.after,&p->after))return AUDIO_TALK_STALE;*s=fresh.after;return AUDIO_TALK_READY;
}
AudioTalkStatus audio_talk_idle_reset(AudioTalkState *s,const AudioTalkState *initial,uint64_t epoch){
 if(!s||!initial||epoch<=s->epoch||s->generation==UINT64_MAX)return AUDIO_TALK_INVALID;
 /* Logical reset cannot stop a live stream or turn unknown into inactive. */
 if(s->digi_mode||s->handle_state!=1||initial->digi_mode||initial->handle_state!=1)return AUDIO_TALK_NEEDS_SPEECH;
 uint64_t gen=s->generation+1;*s=*initial;s->epoch=epoch;s->generation=gen;return AUDIO_TALK_READY;
}

bool audio_talk_snapshot_encode(const AudioTalkState *s,uint8_t *out,size_t size){
 if(!s||!out||size!=AUDIO_TALK_SNAPSHOT_SIZE||s->handle_state>2)return false;
 out[0]=1;for(unsigned i=0;i<8;i++){out[1+i]=(uint8_t)(s->epoch>>(8*i));out[9+i]=(uint8_t)(s->generation>>(8*i));}out[17]=s->digi_mode;out[18]=s->handle_state;return true;
}
