/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_stop_talk.h"
#include <assert.h>
#include <string.h>
static bool live(const RoomStopTalkRequest *q,void *p){return q->audio_request.source.pc==*(uint32_t *)p;}
static bool audio_live(const AudioTalkRequest *q,void *p){return q->source.pc==*(uint32_t *)p;}
int main(void){
 uint32_t pc=5;int machine;int32_t vars[42]={0};
 AudioLogicState audio={.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=4,.generation=8};
 FullResourceRuntime res={.initialized=1,.version=2,.dialect=ACTOR_LOGIC_CLASSIC,.reset_epoch=4};res.catalog.reset_epoch=4;
 AudioHeadlessAdapter a={.audio=&audio,.resources=&res,.module_identity=&machine,.config_generation=9,.bound_audio_generation=8,.reset_epoch=4,.initialized=1};
 memset(a.catalog_sha256,'a',64);a.catalog_sha256[64]=0;memcpy(res.catalog_sha256,a.catalog_sha256,65);
 AudioHeadlessNativeConfig n={.module_identity=&machine,.config_generation=9,.config_known=1,.midi_queue_known=1,.midi_queue_empty=1,.cd=AUDIO_HEADLESS_BACKEND_ABSENT,.mixer=AUDIO_HEADLESS_BACKEND_ABSENT,.midi=AUDIO_HEADLESS_BACKEND_ABSENT,.music_engine=AUDIO_HEADLESS_BACKEND_ABSENT};
 AudioTalkState speech={.epoch=4,.generation=3,.handle_state=1};
 DialogProfile profile={.version=2,.maniac=1,.platform_profile=1,.plain_ltr=1,.plain_conversion=1,.enhancements_disabled=1,.translation_disabled=1,.screen_width=320,.screen_id=1,.strip_count=40,.screen_height=40};memcpy(profile.catalog_sha256,a.catalog_sha256,65);
 NarratorMessage initial_message={.epoch=7};TextUIState initial_ui={.epoch=7,.next_left=40,.next_top=41};int32_t top[TEXT_UI_MAX_STRIPS]={0},bottom[TEXT_UI_MAX_STRIPS]={0};DialogContext d;
 assert(dialog_init(&d,&profile,7,&initial_message,&initial_ui,top,bottom,&a,&n,&speech,true,NULL)==DIALOG_OK);
 d.message.generation=2;d.message.have_msg=8;d.message.talk_delay=9;d.message.keep_text=true;d.ui.generation=5;
 TextPrintState text={.xpos=12,.ypos=3};RoomStopTalkRequest q={.dialog=&d,.text=&text,.speech=&speech,.audio=&a,.config=&n,.vars=vars,.variable_count=42,.version=2,.maniac=1,.screen_top=10,.audio_request={.source={.kind=3,.source_id=1,.pc=5},.epoch=4,.speech_generation=3,.audio_generation=8,.config_generation=9}};memcpy(q.audio_request.source.catalog_sha256,a.catalog_sha256,65);
 DialogContext amiga;profile.platform_profile=2;assert(dialog_init(&amiga,&profile,7,&initial_message,&initial_ui,top,bottom,&a,&n,&speech,true,NULL)==DIALOG_OK);q.dialog=&amiga;RoomStopTalkPlan amiga_plan;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&amiga_plan)==RST_READY);assert(room_stop_talk_ready(&q,live,audio_live,&pc,&amiga_plan)==RST_READY);amiga.ui.epoch++;assert(room_stop_talk_ready(&q,live,audio_live,&pc,&amiga_plan)==RST_STALE);amiga.ui.epoch--;assert(dialog_reset(&amiga,7,8)==DIALOG_OK);assert(room_stop_talk_ready(&q,live,audio_live,&pc,&amiga_plan)==RST_STALE);q.dialog=&d;profile.version=1;assert(dialog_init(&amiga,&profile,7,&initial_message,&initial_ui,top,bottom,&a,&n,&speech,true,NULL)==DIALOG_INVALID);profile.version=2;profile.maniac=0;assert(dialog_init(&amiga,&profile,7,&initial_message,&initial_ui,top,bottom,&a,&n,&speech,false,NULL)==DIALOG_INVALID);
 RoomStopTalkPlan p,save;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_READY);assert(p.after_message.have_msg==0&&p.after_message.talk_delay==0&&!p.after_message.keep_text&&p.after_ui.next_left==12&&p.after_ui.next_top==13&&p.after_speech.generation==4);assert(vars[41]==0&&d.message.have_msg==8&&speech.generation==3);save=p;
 d.profile.catalog_sha256[0]='b';assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE&&!memcmp(&p,&save,sizeof p));d.profile.catalog_sha256[0]='a';
 d.audio_module=NULL;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE&&!memcmp(&p,&save,sizeof p));d.audio_module=&machine;
 d.audio_config_generation++;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE);d.audio_config_generation--;
 d.message.epoch++;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE);d.message.epoch--;d.ui.epoch++;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE);d.ui.epoch--;
 d.ui.has_mask=true;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_BACKGROUND&&!memcmp(&p,&save,sizeof p));d.ui.has_mask=false;
 speech.handle_state=2;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_SPEECH);speech.handle_state=1;
 vars[41]=1;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_ACTOR);vars[41]=0;
 vars[41]=-1;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_ACTOR);vars[41]=128;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_READY&&p.talking_actor==128);vars[41]=0;
 d.ui.post_gui_mask=true;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_BACKGROUND);d.ui.post_gui_mask=false;
 n.mixer=AUDIO_HEADLESS_BACKEND_PRESENT_ACTIVE;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_SPEECH);n.mixer=AUDIO_HEADLESS_BACKEND_ABSENT;
 pc=6;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_STALE);pc=5;
 d.message.generation=UINT64_MAX;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_CAPACITY);d.message.generation=2;
 d.ui.generation=UINT64_MAX;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_CAPACITY);d.ui.generation=5;
 text.xpos=13;assert(room_stop_talk_ready(&q,live,audio_live,&pc,&save)==RST_STALE);text.xpos=12;
 d.epoch=7;d.initial_message=d.message;d.initial_ui=d.ui;AudioTalkState initial_speech=speech;
 assert(room_stop_talk_ready(&q,live,audio_live,&pc,&save)==RST_READY);room_stop_talk_apply(&d,&speech,&save);assert(d.message.have_msg==0&&d.ui.next_top==13&&speech.generation==4&&vars[41]==0);assert(room_stop_talk_ready(&q,live,audio_live,&pc,&save)==RST_STALE);
 assert(dialog_reset(&d,7,8)==DIALOG_OK);assert(audio_talk_idle_reset(&speech,&initial_speech,5)==AUDIO_TALK_READY);
 audio.reset_epoch=5;res.reset_epoch=5;res.catalog.reset_epoch=5;a.reset_epoch=5;q.audio_request.epoch=5;q.audio_request.speech_generation=speech.generation;
 assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_READY&&p.before_message.epoch==8&&p.before_speech.epoch==5&&p.after_ui.next_top==13);
 audio.version=res.version=q.version=d.profile.version=1;q.vars=NULL;q.variable_count=0;d.message.v1_talking_actor=0;
 assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_READY);d.message.v1_talking_actor=2;assert(room_stop_talk_plan(&q,live,audio_live,&pc,&p)==RST_ACTOR);
 return 0;
}
