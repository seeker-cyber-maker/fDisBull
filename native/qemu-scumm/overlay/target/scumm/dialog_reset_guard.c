/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "dialog_reset_guard.h"
#include <stdint.h>
bool dialog_reset_guard(const DialogContext *d,const AudioTalkState *talk,const AudioTalkState *initial,
                        const AudioHeadlessAdapter *bound,const AudioHeadlessNativeConfig *native,
                        const FullResourceRuntime *live,uint64_t epoch)
{
 if(!d||!talk||!initial||!bound||!native||!live||!d->initialized||d->epoch==UINT64_MAX||
    d->message.generation==UINT64_MAX||d->ui.generation==UINT64_MAX||
    d->message.epoch!=d->epoch||d->ui.epoch!=d->epoch||epoch==UINT64_MAX||
    talk->epoch!=epoch||!bound->audio||bound->audio->reset_epoch!=epoch||
    bound->audio->external_uncertain||bound->reset_epoch!=epoch||live->reset_epoch!=epoch||
    live->catalog.reset_epoch!=epoch||bound->resources!=live||
    d->audio_module!=native->module_identity||d->audio_config_generation!=native->config_generation)return false;
 AudioTalkState staged=*talk;
 if(audio_talk_idle_reset(&staged,initial,epoch+1)!=AUDIO_TALK_READY)return false;
 AudioHeadlessAdapter adapter=*bound;AudioLogicState audio=*bound->audio;FullResourceRuntime resource=*live;
 resource.reset_epoch=epoch+1;resource.catalog.reset_epoch=epoch+1;
 adapter.audio=&audio;adapter.resources=&resource;
 return audio_headless_reset(&adapter,native,epoch+1)==AUDIO_HEADLESS_READY;
}
