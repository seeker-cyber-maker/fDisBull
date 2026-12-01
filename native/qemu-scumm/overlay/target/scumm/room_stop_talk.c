/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_stop_talk.h"
#include <string.h>

RoomStopTalkStatus room_stop_talk_plan(const RoomStopTalkRequest *q,RoomStopTalkVerify verify,AudioTalkVerify av,void *opaque,RoomStopTalkPlan *out){
 if(!q||!verify||!av||!out||!q->dialog||!q->text||!q->speech||!q->audio||!q->config||q->variable_count>65536)return RST_INVALID;
 const DialogContext *d=q->dialog;
 bool private_actor=q->maniac&&q->version==1;
 if(!d->initialized||q->version<1||q->version>2||q->dialect!=0||q->maniac>1||(d->profile.platform_profile!=1&&(d->profile.platform_profile!=2||q->version!=2||!q->maniac))||d->profile.version!=q->version||d->profile.dialect!=q->dialect||d->profile.maniac!=q->maniac||(!private_actor&&(!q->vars||q->variable_count<=41)))return RST_INVALID;
 if(d->epoch!=d->message.epoch||d->epoch!=d->ui.epoch||memcmp(d->profile.catalog_sha256,q->audio->catalog_sha256,65)||memcmp(d->profile.catalog_sha256,q->audio_request.source.catalog_sha256,65)||!d->audio_module||d->audio_module!=q->audio->module_identity||d->audio_module!=q->config->module_identity||d->audio_config_generation!=q->audio->config_generation||d->audio_config_generation!=q->config->config_generation)return RST_STALE;
 if(!verify(q,opaque))return RST_STALE;
 int32_t actor=private_actor?d->message.v1_talking_actor:q->vars[41];
 if(actor!=0&&actor<128)return RST_ACTOR;
 if(d->ui.has_mask||d->ui.post_gui_mask)return RST_BACKGROUND;
 if(d->message.generation==UINT64_MAX)return RST_CAPACITY;
 AudioTalkPlan a;AudioTalkStatus as=audio_talk_idle_plan(q->speech,q->audio,q->config,&q->audio_request,av,opaque,&a);
 if(as!=AUDIO_TALK_READY)return as==AUDIO_TALK_STALE?RST_STALE:as==AUDIO_TALK_CAPACITY?RST_CAPACITY:RST_SPEECH;
 if(q->audio->audio->version!=q->version)return RST_INVALID;
 TextUIPlan ui;TextUIStatus us=text_ui_plan(&d->ui,NULL,TEXT_UI_RESTORE_EMPTY,q->text->xpos,q->text->ypos,q->screen_top,&ui);
 if(us!=TEXT_UI_OK)return us==TEXT_UI_CAPACITY?RST_CAPACITY:RST_BACKGROUND;
 RoomStopTalkPlan p={0};p.before_message=d->message;p.after_message=d->message;p.before_ui=d->ui;p.after_ui=ui.after;p.before_speech=*q->speech;p.after_speech=a.after;p.talking_actor=actor;
 p.after_message.have_msg=0;p.after_message.talk_delay=0;p.after_message.keep_text=false;p.after_message.generation++;
 *out=p;return RST_READY;
}
RoomStopTalkStatus room_stop_talk_ready(const RoomStopTalkRequest *q,RoomStopTalkVerify v,AudioTalkVerify av,void *opaque,const RoomStopTalkPlan *expected){
 if(!expected)return RST_INVALID;RoomStopTalkPlan fresh;RoomStopTalkStatus s=room_stop_talk_plan(q,v,av,opaque,&fresh);if(s!=RST_READY)return s;
 return memcmp(&fresh,expected,sizeof fresh)?RST_STALE:RST_READY;
}
void room_stop_talk_apply(DialogContext *d,AudioTalkState *s,const RoomStopTalkPlan *p){*s=p->after_speech;d->message=p->after_message;d->ui=p->after_ui;}
