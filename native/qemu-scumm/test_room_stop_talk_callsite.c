/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_stop_talk_callsite.h"
#include <assert.h>
#include <string.h>
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;
 ScummFullState f={0};ScummState cpu={0};int32_t vars[64]={0};vars[40]=3;f.vars=vars;f.variable_count=64;
 ActorLogicActor actor[1]={0};f.actor_enabled=true;f.actor.state=(ActorLogicState){.actors=actor,.actor_count=1,.room_context_known=true,.current_room=2,.room_generation=7,.reset_epoch=3};
 RoomOwnedState initial={0};RoomOwnedContext room;assert(room_owned_init(&room,2,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,hash,&f.actor.state,&initial,1));f.room_owned_context=&room;
 TextPrintContext text={0};text.screen_width=320;memcpy(text.catalog_sha256,hash,65);f.text_context=&text;
 DialogContext dialog={0};dialog.profile.platform_profile=1;dialog.profile.screen_width=320;dialog.profile.screen_top=4;dialog.profile.maniac=1;memcpy(dialog.profile.catalog_sha256,hash,65);f.dialog_context=&dialog;
 AudioCatalogContext audio={0};f.audio_context=&audio;f.audio_talk_enabled=true;f.view_id=1;f.active_slot=2;f.active_generation=9;memcpy(f.active_code_sha256,hash,65);
 const uint8_t code[]={0xf2,40};ScummViewResource resource={.bytes=code,.size=sizeof code,.version=2,.dialect=0};memcpy(resource.sha256,hash,65);
 ScummCodeView view={.resource=&resource,.body_size=sizeof code};memcpy(view.body_sha256,hash,65);ScummCodeView slots[1];ScummViewRegistry registry={.views=slots,.capacity=1};uint32_t id;assert(scumm_view_intern(&registry,&view,&id));f.live_view_registry=&registry;
 RoomStopTalkCpuCallsite live={.load={.full=&f,.cpu=&cpu,.code=code,.size=sizeof code,.version=2,.dialect=0}};
 live.request=(RoomSameLoadRequest){.resolved_target=3,.version=2,.dialect=0,.profile=room.profile};live.request.source=(RoomOwnedRequest){.epoch=1,.generation=0,.actor_epoch=3,.room_generation=7,.source_view_id=1,.pc=0,.slot=2,.slot_generation=9,.expected_room=2};memcpy(live.request.source.code_sha256,hash,65);memcpy(live.request.source.catalog_sha256,hash,65);
 RoomStopTalkRequest q={.dialog=&dialog,.text=&text.current,.speech=&f.audio_talk,.audio=&f.audio_adapter,.config=&f.audio_native,.vars=vars,.variable_count=64,.version=2,.dialect=0,.maniac=1,.screen_top=4};
 assert(room_stop_talk_cpu_verify(&q,&live));room.profile=2;assert(!room_stop_talk_cpu_verify(&q,&live));dialog.profile.platform_profile=2;live.request.profile=2;assert(room_stop_talk_cpu_verify(&q,&live));dialog.profile.platform_profile=1;assert(!room_stop_talk_cpu_verify(&q,&live));room.profile=1;live.request.profile=1;
 cpu.pc=1;assert(!room_stop_talk_cpu_verify(&q,&live));cpu.pc=0;
 f.active_generation++;assert(!room_stop_talk_cpu_verify(&q,&live));f.active_generation--;
 vars[40]=4;assert(!room_stop_talk_cpu_verify(&q,&live));vars[40]=3;
 room.epoch++;assert(!room_stop_talk_cpu_verify(&q,&live));room.epoch--;
 f.actor.state.reset_epoch++;assert(!room_stop_talk_cpu_verify(&q,&live));f.actor.state.reset_epoch--;
 AudioTalkRequest ar={.source={.kind=3,.source_id=1,.pc=0,.slot=2,.slot_generation=9},.epoch=4,.speech_generation=5,.audio_generation=6,.config_generation=7};
 memcpy(ar.source.code_sha256,hash,65);memcpy(ar.source.catalog_sha256,hash,65);f.audio_talk.epoch=4;f.audio_talk.generation=5;audio.current.generation=6;f.audio_native.config_generation=7;
 assert(room_stop_talk_cpu_audio_verify(&ar,&live));ar.speech_generation++;assert(!room_stop_talk_cpu_audio_verify(&ar,&live));ar.speech_generation--;
 ar.audio_generation++;assert(!room_stop_talk_cpu_audio_verify(&ar,&live));ar.audio_generation--;
 ar.config_generation++;assert(!room_stop_talk_cpu_audio_verify(&ar,&live));ar.config_generation--;
 ar.source.catalog_sha256[0]='b';assert(!room_stop_talk_cpu_audio_verify(&ar,&live));ar.source.catalog_sha256[0]='a';
 q.text=NULL;assert(!room_stop_talk_cpu_verify(&q,&live));q.text=&text.current;
 const uint8_t other[]={0xf2,40};live.load.code=other;assert(!room_stop_talk_cpu_verify(&q,&live));
 return 0;
}
