/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/narrator_callsite.h"
#include <assert.h>
#include <string.h>
int main(void){
 int32_t vars[64]={0};vars[40]=255;ScummState cpu={0};
 TextPrintContext text={.plain_conversion_profile=true,.enhancements_disabled=true,.translation_disabled=true,.screen_width=320};text.current.epoch=3;memset(text.catalog_sha256,'c',64);
 DialogContext dialog={.initialized=true,.epoch=7};dialog.profile=(DialogProfile){.version=2,.platform_profile=1,.plain_ltr=1,.screen_width=320,.screen_id=1,.strip_count=40,.screen_height=200};memset(dialog.profile.catalog_sha256,'c',64);dialog.message.epoch=dialog.ui.epoch=7;
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=1,.text_context=&text,.dialog_context=&dialog,.audio_talk_enabled=true};full.audio_talk.epoch=5;
 AudioCatalogContext audio={0};audio.current.generation=8;full.audio_context=&audio;full.audio_native.config_generation=9;int module=0;full.audio_native.module_identity=&module;dialog.audio_module=&module;dialog.audio_config_generation=9;
 uint8_t code[]={0x94,40,'A',0};ScummViewResource resource={.bytes=code,.size=sizeof code};memset(resource.sha256,'a',64);
 ScummCodeView view={.resource=&resource,.body_size=sizeof code};memset(view.body_sha256,'a',64);assert(text_source_from_view(&view,1,&full.active_text_source));
 ScummInsn insn;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&insn));
 TextUIVirtualScreen screen={.id=1,.strip_count=40,.height=200,.tdirty=dialog.top,.bdirty=dialog.bottom};
 NarratorCpuCallsite live={.text={.full=&full,.code=code,.size=sizeof code,.pc=0,.version=2},.cpu=&cpu,.screen=&screen};
 live.prepare=(TextPrepareRequest){.print={.version=2,.enhancements_disabled=true,.translation_disabled=true,.plain_conversion_profile=true,.epoch=3,.resolved_actor=255,.screen_width=320,.code=code,.code_size=sizeof code,.source=full.active_text_source,.insn=insn},.variables=vars,.variable_count=64,.platform_profile=1,.game_known=1,.demo_known=1};
 assert(text_prepare_plan(&text.current,&live.prepare,narrator_cpu_prepare_verify,&live,&live.prepared)==PREP_READY);
 NarratorRequest q={.profile_version=1,.version=2,.features_known=true,.demo_known=true,.no_shadow=true,.plain_ltr=true,.platform_profile=1,.screen_width=320,.text_live=&text.current,.converted=&live.prepared.after,.message=&dialog.message,.ui=&dialog.ui,.screen=&screen,.speech=&full.audio_talk,.audio=&full.audio_adapter,.audio_config=&full.audio_native,.vars=vars,.variable_count=64};
 q.audio_request=(AudioTalkRequest){.source={.kind=3,.source_id=1},.epoch=5,.audio_generation=8,.config_generation=9};memset(q.audio_request.source.code_sha256,'a',64);memset(q.audio_request.source.catalog_sha256,'c',64);
 assert(narrator_cpu_verify(&q,&live));cpu.pc++;assert(!narrator_cpu_verify(&q,&live));cpu.pc--;
 dialog.ui.epoch++;assert(!narrator_cpu_verify(&q,&live));dialog.ui.epoch--;
 dialog.message.epoch++;assert(!narrator_cpu_verify(&q,&live));dialog.message.epoch--;
 dialog.audio_config_generation++;assert(!narrator_cpu_verify(&q,&live));dialog.audio_config_generation--;
 dialog.audio_module=NULL;assert(!narrator_cpu_verify(&q,&live));dialog.audio_module=&module;
 q.capture_history=true;assert(!narrator_cpu_verify(&q,&live));q.capture_history=false;vars[40]=1;assert(!narrator_cpu_verify(&q,&live));vars[40]=255;
 dialog.message.generation++;assert(!narrator_cpu_verify(&q,&live));dialog.message.generation--;
 q.audio_request.source.slot=1;assert(!narrator_cpu_verify(&q,&live));q.audio_request.source.slot=0;
 full.active_text_source.entry_id++;assert(!narrator_cpu_verify(&q,&live));
 return 0;
}
