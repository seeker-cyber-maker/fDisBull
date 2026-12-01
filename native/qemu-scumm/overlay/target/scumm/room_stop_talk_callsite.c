/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_stop_talk_callsite.h"
#include <string.h>
bool room_stop_talk_cpu_verify(const RoomStopTalkRequest *q,void *opaque){
 const RoomStopTalkCpuCallsite *l=opaque;
 if(!q||!l||!l->load.full)return false;
 const ScummFullState *f=l->load.full;const DialogContext *d=f->dialog_context;
 if(!d||!f->text_context||!f->audio_context||!f->audio_talk_enabled||!f->room_owned_context||
    !((f->room_owned_context->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&d->profile.platform_profile==1)||
      (f->room_owned_context->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&d->profile.platform_profile==2))||
    q->dialog!=d||q->text!=&f->text_context->current||q->speech!=&f->audio_talk||
    q->audio!=&f->audio_adapter||q->config!=&f->audio_native||q->vars!=f->vars||
    q->variable_count!=f->variable_count||q->version!=l->load.version||q->dialect!=l->load.dialect||
    q->maniac!=d->profile.maniac||q->screen_top!=d->profile.screen_top||
    l->request.source.epoch!=f->room_owned_context->epoch||l->request.source.generation!=f->room_owned_context->generation||
    l->request.source.actor_epoch!=f->actor.state.reset_epoch||l->request.source.room_generation!=f->actor.state.room_generation||
    l->request.source.expected_room!=f->actor.state.current_room||
    d->profile.screen_width!=f->text_context->screen_width||
    memcmp(d->profile.catalog_sha256,f->text_context->catalog_sha256,65)||
    l->request.resolved_target==(int32_t)f->actor.state.current_room)return false;
 return room_same_load_cpu_validate(&l->request,&f->actor.state,f->room_owned_context,(void *)&l->load);
}
bool room_stop_talk_cpu_audio_verify(const AudioTalkRequest *q,void *opaque){
 const RoomStopTalkCpuCallsite *l=opaque;if(!q||!l||!l->load.full)return false;
 const ScummFullState *f=l->load.full;const ActorLogicSource *s=&q->source;
 return f->text_context&&f->audio_context&&s->kind==3&&s->source_id==f->view_id&&
  s->pc==l->request.source.pc&&s->slot==f->active_slot&&s->slot_generation==f->active_generation&&
  !memcmp(s->code_sha256,f->active_code_sha256,65)&&
  !memcmp(s->catalog_sha256,f->text_context->catalog_sha256,65)&&
  q->epoch==f->audio_talk.epoch&&q->speech_generation==f->audio_talk.generation&&
  q->audio_generation==f->audio_context->current.generation&&q->config_generation==f->audio_native.config_generation;
}

bool room_start_cpu_fade_verify(const RoomOwnedRequest *q,void *opaque){
 const RoomStopTalkCpuCallsite *l=opaque;if(!q||!l||q!=&l->request.source||!l->load.full)return false;
 const ScummFullState *f=l->load.full;return f->room_owned_context&&room_same_load_cpu_validate(&l->request,&f->actor.state,f->room_owned_context,(void *)&l->load);
}
