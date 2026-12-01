/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/dialog_reset_guard.h"
#include <assert.h>
#include <string.h>
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;int module=0;int32_t vars[38]={0};
 AudioLogicState audio={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=2,.generation=1},initial=audio;
 FullResourceRuntime resources={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=2,.initialized=true};
 resources.catalog.reset_epoch=2;memcpy(resources.catalog_sha256,hash,65);
 AudioHeadlessNativeConfig native={.module_identity=&module,.config_generation=1,.config_known=1,.midi_queue_known=1,.midi_queue_empty=1,.cd=AUDIO_HEADLESS_BACKEND_ABSENT,.mixer=AUDIO_HEADLESS_BACKEND_ABSENT,.midi=AUDIO_HEADLESS_BACKEND_ABSENT,.music_engine=AUDIO_HEADLESS_BACKEND_ABSENT};
 AudioHeadlessAdapter adapter={0};assert(audio_headless_bind(&adapter,&native,&audio,&initial,hash,&resources,vars,38)==AUDIO_HEADLESS_READY);
 DialogContext dialog={.initialized=true,.epoch=7,.audio_module=&module,.audio_config_generation=1};dialog.message.epoch=dialog.ui.epoch=7;
 AudioTalkState speech={.epoch=2,.handle_state=1},initial_speech=speech;
 assert(dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));
 speech.handle_state=0;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));speech.handle_state=1;
 speech.epoch++;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));speech.epoch--;
 audio.external_uncertain=true;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));audio.external_uncertain=false;
 native.config_generation++;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));native.config_generation--;
 resources.catalog.reset_epoch++;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));resources.catalog.reset_epoch--;
 dialog.audio_config_generation++;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));dialog.audio_config_generation--;
 dialog.audio_module=NULL;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));dialog.audio_module=&module;
 dialog.ui.epoch++;assert(!dialog_reset_guard(&dialog,&speech,&initial_speech,&adapter,&native,&resources,2));dialog.ui.epoch--;
 assert(audio.reset_epoch==2&&speech.epoch==2&&resources.reset_epoch==2&&dialog.epoch==7);
 return 0;
}
