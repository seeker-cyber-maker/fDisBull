/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "narrator_callsite.h"
#include <string.h>
bool narrator_cpu_prepare_verify(const TextPrepareRequest *r,void *opaque){
 const NarratorCpuCallsite *live=opaque;if(!r||!live||!live->cpu||!live->text.full)return false;
 const ScummFullState *f=live->text.full;const DialogContext *d=f->dialog_context;
 if(!d||!d->initialized||!f->text_context||live->cpu->pc!=live->text.pc||
    d->message.epoch!=d->epoch||d->ui.epoch!=d->epoch||
    d->audio_module!=f->audio_native.module_identity||d->audio_config_generation!=f->audio_native.config_generation||
    r->variables!=f->vars||r->variable_count!=f->variable_count||
    r->variable_generation!=live->cpu->retired||r->slot_color_generation!=d->message.generation||
    r->slot_color_before!=d->message.string_slot_color||r->platform_profile!=d->profile.platform_profile||
    r->game_known!=1||r->maniac!=d->profile.maniac||r->demo_known!=1||r->demo!=d->profile.demo||
    d->profile.screen_width!=f->text_context->screen_width||d->profile.screen_width%8||
    d->profile.strip_count!=d->profile.screen_width/8||
    (f->camera_context&&f->camera_context->profile.screen_width!=d->profile.screen_width)||
    memcmp(d->profile.catalog_sha256,f->text_context->catalog_sha256,65))return false;
 return text_cpu_validate_base(&r->print,(void *)&live->text);
}
bool narrator_cpu_audio_verify(const AudioTalkRequest *r,void *opaque){
 const NarratorCpuCallsite *live=opaque;if(!r||!live||!live->text.full)return false;
 const ScummFullState *f=live->text.full;const ActorLogicSource *a=&r->source;
 return f->audio_talk_enabled&&f->text_context&&a->kind==3&&a->source_id==f->view_id&&a->pc==live->text.pc&&
  a->slot==f->active_slot&&a->slot_generation==f->active_generation&&
  !memcmp(a->code_sha256,f->active_text_source.code_sha256,65)&&
  !memcmp(a->catalog_sha256,f->text_context->catalog_sha256,65)&&
  r->epoch==f->audio_talk.epoch&&r->speech_generation==f->audio_talk.generation&&
  f->audio_context&&r->audio_generation==f->audio_context->current.generation&&
  r->config_generation==f->audio_native.config_generation&&
  narrator_cpu_prepare_verify(&live->prepare,opaque);
}
bool narrator_cpu_verify(const NarratorRequest *r,void *opaque){
 const NarratorCpuCallsite *live=opaque;if(!r||!live||!live->text.full)return false;
 const ScummFullState *f=live->text.full;const DialogContext *d=f->dialog_context;
 if(!d||!f->text_context||!r->screen||r->capture_history!=f->capture_scene||
    r->text_live!=&f->text_context->current||r->converted!=&live->prepared.after||
    r->message!=&d->message||r->ui!=&d->ui||r->screen!=live->screen||
    r->speech!=&f->audio_talk||r->audio!=&f->audio_adapter||r->audio_config!=&f->audio_native||
    r->vars!=f->vars||r->variable_count!=f->variable_count||r->version!=d->profile.version||
    r->profile_version!=1||r->dialect!=d->profile.dialect||r->maniac!=d->profile.maniac||r->demo!=d->profile.demo||
    !r->features_known||!r->demo_known||!r->no_shadow||r->plain_ltr!=d->profile.plain_ltr||
    r->old256!=d->profile.old256||r->color16!=d->profile.color16||
    r->platform_profile!=d->profile.platform_profile||r->screen_width!=d->profile.screen_width||
    r->screen_top!=d->profile.screen_top||r->default_text_speed!=d->message.default_text_speed||
    r->string_color!=live->prepared.slot_color_after||r->screen->tdirty!=d->top||r->screen->bdirty!=d->bottom||
    r->screen->id!=d->profile.screen_id||r->screen->strip_count!=d->profile.strip_count||
    r->screen->topline!=d->profile.screen_topline||r->screen->height!=d->profile.screen_height)return false;
 TextPreparePlan check;
 return text_prepare_plan(&f->text_context->current,&live->prepare,narrator_cpu_prepare_verify,opaque,&check)==PREP_READY&&
  !memcmp(&check,&live->prepared,sizeof check)&&narrator_cpu_audio_verify(&r->audio_request,opaque);
}
