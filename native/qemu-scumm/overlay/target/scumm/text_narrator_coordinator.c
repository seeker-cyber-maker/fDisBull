/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_narrator_coordinator.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>
/* actor.cpp 3450-3519,3545-3589; string.cpp 949-1205; gfx.cpp 1271;
 * charset.cpp 903-1002; vars.cpp 113-161 at pinned 38af1883. */
static bool tr(NarratorPlan *p,NarratorTraceKind k,int32_t s,int32_t b,int32_t a){if(!p->capture_history)return true;if(p->trace_count==NARRATOR_TRACE_MAX){p->history_truncated=true;return true;}p->trace[p->trace_count++]=(NarratorTrace){k,s,b,a};return true;}
static void uc(NarratorPlan *p,int field,int32_t before,int32_t after){if(before!=after)(void)tr(p,NC_UI_CHANGE,field,before,after);}
static bool uiop(NarratorPlan *p,TextUIState *ui,TextUIVirtualScreen *vs,TextUIOperation op,int32_t a,int32_t b,int32_t c){
 TextUIState old=*ui;TextUIPlan change;if(text_ui_plan(ui,vs,op,a,b,c,&change)!=TEXT_UI_OK)return false;
 if(op==TEXT_UI_RESTORE_EMPTY||op==TEXT_UI_ADVANCE){uc(p,1,old.next_left,change.after.next_left);uc(p,2,old.next_top,change.after.next_top);}
 else if(op==TEXT_UI_FOCUS_CLEAR)uc(p,13,old.focus_active,change.after.focus_active);
 else if(op==TEXT_UI_GLYPH){
  uc(p,3,old.left,b);uc(p,4,old.top,c);
  if(old.first_char){uc(p,9,old.text_rect.left,b);uc(p,10,old.text_rect.top,c);uc(p,11,old.text_rect.right,b);uc(p,12,old.text_rect.bottom,c);uc(p,6,1,0);}
  for(size_t i=0;i<change.strip_count;i++){if(change.before_top[i]!=change.after_top[i])(void)tr(p,NC_DIRTY_TOP,(int32_t)i,change.before_top[i],change.after_top[i]);if(change.before_bottom[i]!=change.after_bottom[i])(void)tr(p,NC_DIRTY_BOTTOM,(int32_t)i,change.before_bottom[i],change.after_bottom[i]);}
  uc(p,7,old.has_mask,change.after.has_mask);uc(p,8,old.text_screen,change.after.text_screen);uc(p,9,old.first_char?b:old.text_rect.left,change.after.text_rect.left);uc(p,3,b,change.after.left);
  uc(p,11,old.first_char?b:old.text_rect.right,change.after.text_rect.right);uc(p,12,old.first_char?c:old.text_rect.bottom,change.after.text_rect.bottom);
 }
 return text_ui_commit(ui,vs,&change)==TEXT_UI_OK;
}
NarratorStatus narrator_message_reset(NarratorMessage *s,const NarratorMessage *initial,uint64_t epoch,NarratorResetVerify verify,void *opaque){if(!s||!initial||!verify||epoch<=s->epoch||s->generation==UINT64_MAX)return NC_INVALID;if(!verify(s,initial,epoch,opaque))return NC_STALE;uint64_t generation=s->generation+1;*s=*initial;s->epoch=epoch;s->generation=generation;return NC_OK;}
NarratorStatus narrator_plan(const NarratorRequest *q,NarratorVerify verify,AudioTalkVerify audio_verify,void *opaque,NarratorPlan *out){
 if(!q||!verify||!audio_verify||!out||!q->text_live||!q->converted||!q->message||!q->ui||!q->screen||!q->speech||!q->audio||!q->audio_config||!q->vars||q->variable_count>65536)return NC_INVALID;
 if(q->profile_version!=1||q->version>2||q->dialect||!q->plain_ltr||!q->no_shadow||!q->features_known||!q->demo_known||q->platform_profile!=1||!q->screen_width||q->screen_width>32768||q->converted->actor_to_print!=255||q->converted->center||q->converted->overhead)return NC_PROFILE;
 if(!verify(q,opaque)||q->text_live->generation==UINT64_MAX||q->converted->generation!=q->text_live->generation+1||q->text_live->epoch!=q->converted->epoch||!q->converted->has_source||q->converted->source.kind!=3||q->converted->source.id!=q->audio_request.source.source_id||q->converted->instruction_pc!=q->audio_request.source.pc||q->converted->source_slot!=q->audio_request.source.slot||q->converted->source_slot_generation!=q->audio_request.source.slot_generation||memcmp(q->converted->source.code_sha256,q->audio_request.source.code_sha256,65))return NC_STALE;
 if(q->message->generation==UINT64_MAX)return NC_CAPACITY;
 /* Owner epochs are independent; callback binds each live checkpoint. */
 if(q->message->renderer_charset_id!=0)return NC_PROFILE;
 bool private_actor=q->maniac&&q->version<=1;if(q->version==0&&!private_actor)return NC_PROFILE;
 unsigned ci=q->version==0?10:7;if(q->variable_count<=ci||(!private_actor&&q->variable_count<=41))return NC_INVALID;
 int32_t talking=private_actor?q->message->v1_talking_actor:q->vars[41];if((talking!=0&&talking<128)||q->message->keep_text||q->message->have_actor_speech_msg)return NC_SPEECH;
 if(q->message->have_msg<0||q->message->have_msg>255||q->message->talk_delay<INT16_MIN||q->message->talk_delay>INT16_MAX||q->message->msg_count<0||q->message->msg_count>255||q->message->buffer_pos<0||q->message->buffer_pos>512)return NC_INVALID;
 if(q->ui->has_mask||q->ui->post_gui_mask)return NC_BACKGROUND;
 if(q->default_text_speed!=q->message->default_text_speed)return NC_STALE;uint8_t slot_color=q->version==0?14:(q->maniac&&q->demo?(q->version==2?15:1):q->message->string_slot_color);if(q->string_color!=slot_color)return NC_STALE;uint8_t renderer=slot_color;if((q->old256||(q->version>=2&&q->color16))&&(renderer&0x80))return NC_PROFILE;if(q->old256)renderer&=0x7f;else if(q->version>=2&&q->color16)renderer&=0x0f;
 if(q->screen->id==0)return NC_LAYOUT;
 if(q->screen->strip_count==0||q->screen->strip_count>TEXT_UI_MAX_STRIPS||!q->screen->tdirty||!q->screen->bdirty)return NC_LAYOUT;
 AudioTalkPlan ap;AudioTalkStatus as=audio_talk_idle_plan(q->speech,q->audio,q->audio_config,&q->audio_request,audio_verify,opaque,&ap);if(as!=AUDIO_TALK_READY)return as==AUDIO_TALK_STALE?NC_STALE:NC_SPEECH;if(q->audio->audio->version!=q->version)return NC_PROFILE;
 size_t n=0;while(n<512&&q->converted->charset[n]){uint8_t c=q->converted->charset[n];if(c<32||c>=127||c=='@')return NC_LAYOUT;n++;}if(n==512||n>48)return NC_CAPACITY;
 int32_t x=q->converted->xpos;int64_t y=(int64_t)q->converted->ypos+q->screen_top;if(x<0||y<0||y>INT16_MAX-8||(int64_t)x+8*(int64_t)n>q->screen_width||(int64_t)x+8*(int64_t)n>(int64_t)q->converted->right+1||q->default_text_speed<0||q->default_text_speed>UINT16_MAX||(int64_t)60+(int64_t)n*q->default_text_speed>INT16_MAX)return NC_LAYOUT;
 NarratorPlan p={0};p.capture_history=q->capture_history;p.source=q->audio_request.source;p.text_before=*q->text_live;p.text_after=*q->converted;p.before=*q->message;p.after=*q->message;p.ui_before=*q->ui;p.ui_after=*q->ui;p.speech_before=*q->speech;p.speech_after=ap.after;p.strips=q->screen->strip_count;p.screen_id=q->screen->id;p.screen_topline=q->screen->topline;p.screen_height=q->screen->height;
 for(size_t i=0;i<p.strips;i++){p.before_top[i]=p.after_top[i]=q->screen->tdirty[i];p.before_bottom[i]=p.after_bottom[i]=q->screen->bdirty[i];}
 TextUIVirtualScreen v=*q->screen;v.tdirty=p.after_top;v.bdirty=p.after_bottom;
 p.var_index[0]=3;p.var_index[1]=(uint16_t)ci;p.var_count=2;if(!private_actor)p.var_index[p.var_count++]=41;for(size_t i=0;i<p.var_count;i++)p.vars_before[i]=p.vars_after[i]=q->vars[p.var_index[i]];
 if(slot_color!=p.after.string_slot_color&&!tr(&p,NC_SLOT_COLOR,0,p.after.string_slot_color,slot_color))return NC_CAPACITY;p.after.string_slot_color=slot_color;
 if(!tr(&p,NC_STOP_SOUND,0,0,0)||!tr(&p,NC_HAVE_MSG,0,p.after.have_msg,0)||!tr(&p,NC_DELAY,0,p.after.talk_delay,0)||!tr(&p,NC_KEEP_TEXT,0,p.after.keep_text,0))return NC_CAPACITY;p.after.have_msg=0;p.after.talk_delay=0;p.after.keep_text=false;
 if(!uiop(&p,&p.ui_after,&v,TEXT_UI_RESTORE_EMPTY,q->converted->xpos,q->converted->ypos,q->screen_top)||!tr(&p,NC_RESTORE,0,0,0)||!uiop(&p,&p.ui_after,&v,TEXT_UI_FOCUS_CLEAR,0,0,0)||!tr(&p,NC_FOCUS,0,0,0)||!tr(&p,NC_TALK_ACTOR,private_actor?-1:41,talking,255))return NC_BACKGROUND;
 if(private_actor)p.after.v1_talking_actor=255;else p.vars_after[2]=255;
 uint8_t old_charset=p.after.charset_color;p.after.charset_color=(uint8_t)q->string_color;if(!tr(&p,NC_CHARSET_SETUP,0,old_charset,p.after.charset_color)||!tr(&p,NC_BUFFER_POS,0,p.after.buffer_pos,0)||!tr(&p,NC_DELAY,0,p.after.talk_delay,0)||!tr(&p,NC_HAVE_MSG,0,p.after.have_msg,255))return NC_CAPACITY;p.after.buffer_pos=0;p.after.talk_delay=0;p.after.have_msg=255;
 if(!tr(&p,NC_VAR_WRITE,3,p.vars_after[0],255)||!tr(&p,NC_VAR_WRITE,(int32_t)ci,p.vars_after[1],0))return NC_CAPACITY;p.vars_after[0]=255;p.vars_after[1]=0;if(!tr(&p,NC_SPEECH_FLAG,0,p.after.have_actor_speech_msg,1))return NC_CAPACITY;p.after.have_actor_speech_msg=true;
 (void)tr(&p,NC_RENDERER_FIELD,12,p.after.force_2byte_height,0);p.after.force_2byte_height=false;
 uc(&p,4,p.ui_after.top,(int32_t)y);p.ui_after.top=(int32_t)y;(void)tr(&p,NC_RENDERER_FIELD,9,p.after.renderer_start_left,q->converted->xpos);p.after.renderer_start_left=q->converted->xpos;uc(&p,3,p.ui_after.left,q->converted->xpos);p.ui_after.left=q->converted->xpos;uc(&p,5,p.ui_after.right,q->converted->right);p.ui_after.right=q->converted->right;(void)tr(&p,NC_RENDERER_FIELD,10,p.after.renderer_center,q->converted->center);p.after.renderer_center=q->converted->center;(void)tr(&p,NC_RENDERER_FIELD,8,p.after.renderer_color,renderer);p.after.renderer_color=renderer;
 if(!tr(&p,NC_DISPLAY_SETUP,0,0,0)||!tr(&p,NC_DELAY,0,p.after.talk_delay,60))return NC_CAPACITY;p.after.talk_delay=60;
 if(!uiop(&p,&p.ui_after,&v,TEXT_UI_RESTORE_EMPTY,q->converted->xpos,q->converted->ypos,q->screen_top)||!tr(&p,NC_RESTORE,0,0,0))return NC_BACKGROUND;
 if(!tr(&p,NC_MSGCOUNT,0,p.after.msg_count,0))return NC_CAPACITY;p.after.msg_count=0;(void)tr(&p,NC_RENDERER_FIELD,11,p.after.charset_disable_offsets_x,1);p.after.charset_disable_offsets_x=true;uc(&p,6,p.ui_after.first_char,1);p.ui_after.first_char=true;
 for(size_t i=0;i<n;i++){if(!tr(&p,NC_BUFFER_POS,0,(int32_t)i,(int32_t)i+1))return NC_CAPACITY;int32_t left=p.ui_after.next_left,top=p.ui_after.next_top;if(!uiop(&p,&p.ui_after,&v,TEXT_UI_GLYPH,q->converted->charset[i],left,top)||!tr(&p,NC_GLYPH,q->converted->charset[i],left,top))return NC_LAYOUT;p.after.msg_count++;if(!tr(&p,NC_MSGCOUNT,0,(int32_t)i,(int32_t)i+1)||!uiop(&p,&p.ui_after,&v,TEXT_UI_ADVANCE,0,0,0)||!tr(&p,NC_CURSOR,0,left,p.ui_after.next_left))return NC_CAPACITY;int32_t before=p.after.talk_delay;p.after.talk_delay+=q->default_text_speed;if(!tr(&p,NC_DELAY,0,before,p.after.talk_delay)||!tr(&p,NC_VAR_WRITE,(int32_t)ci,p.vars_after[1],p.vars_after[1]+1))return NC_CAPACITY;p.vars_after[1]++;}
 if(!tr(&p,NC_BUFFER_POS,0,(int32_t)n,(int32_t)n+1)||!tr(&p,NC_HAVE_MSG,0,255,1)||!tr(&p,NC_KEEP_TEXT,0,0,0)||!tr(&p,NC_MSGCOUNT,0,(int32_t)n,0))return NC_CAPACITY;p.after.buffer_pos=(int32_t)n+1;p.after.have_msg=1;p.after.keep_text=false;p.after.msg_count=0;p.after.generation++;if(!tr(&p,NC_FINISH,0,255,1))return NC_CAPACITY;*out=p;return NC_OK;
}
NarratorStatus narrator_commit(const NarratorRequest *q,NarratorVerify verify,AudioTalkVerify audio_verify,void *opaque,const NarratorPlan *expected,TextPrintState *text_live,NarratorMessage *message,TextUIState *ui,TextUIVirtualScreen *screen,AudioTalkState *speech,int32_t *vars){
 if(!q||!expected||expected->strips>TEXT_UI_MAX_STRIPS||expected->var_count>3||!text_live||!message||!ui||!screen||!speech||!vars||q->text_live!=text_live||q->message!=message||q->ui!=ui||q->screen!=screen||q->speech!=speech||q->vars!=vars)return NC_INVALID;
 if(memcmp(text_live,&expected->text_before,sizeof *text_live)||memcmp(message,&expected->before,sizeof *message)||memcmp(ui,&expected->ui_before,sizeof *ui)||memcmp(speech,&expected->speech_before,sizeof *speech)||screen->id!=expected->screen_id||screen->strip_count!=expected->strips||screen->topline!=expected->screen_topline||screen->height!=expected->screen_height||!screen->tdirty||!screen->bdirty)return NC_STALE;
 for(size_t i=0;i<expected->strips;i++)if(screen->tdirty[i]!=expected->before_top[i]||screen->bdirty[i]!=expected->before_bottom[i])return NC_STALE;
 for(size_t i=0;i<expected->var_count;i++)if(expected->var_index[i]>=q->variable_count||vars[expected->var_index[i]]!=expected->vars_before[i])return NC_STALE;
 NarratorPlan *fresh=malloc(sizeof *fresh);if(!fresh)return NC_CAPACITY;NarratorStatus st=narrator_plan(q,verify,audio_verify,opaque,fresh);
 if(st!=NC_OK){free(fresh);return st;}
 /* All fields and padding in the generated plan were initialized from the
  * same borrowed objects; compare the entire regenerated staged transaction. */
 if(memcmp(fresh,expected,sizeof *fresh)){free(fresh);return NC_STALE;}
 for(size_t i=0;i<fresh->strips;i++){screen->tdirty[i]=fresh->after_top[i];screen->bdirty[i]=fresh->after_bottom[i];}
 for(size_t i=0;i<fresh->var_count;i++)vars[fresh->var_index[i]]=fresh->vars_after[i];
 *text_live=fresh->text_after;*message=fresh->after;*ui=fresh->ui_after;*speech=fresh->speech_after;free(fresh);return NC_OK;
}
