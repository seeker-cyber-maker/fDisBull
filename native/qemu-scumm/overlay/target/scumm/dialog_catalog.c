/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qnum.h"
#include "qobject/qlist.h"
#include "dialog_catalog.h"
static bool number(const QDict *d,const char *key,int64_t lo,int64_t hi,int64_t *value,Error **errp){QNum *n=qobject_to(QNum,qdict_get(d,key));if(!n||n->kind==QNUM_DOUBLE||!qnum_get_try_int(n,value)||*value<lo||*value>hi){error_setg(errp,"SCUMM_FULL: invalid dialog %s",key);return false;}return true;}
static bool flag(const QDict *d,const char *key,bool *value,Error **errp){QBool *b=qobject_to(QBool,qdict_get(d,key));if(!b){error_setg(errp,"SCUMM_FULL: invalid dialog %s",key);return false;}*value=qbool_get_bool(b);return true;}
static bool list(const QDict *d,const char *key,size_t count,int32_t lo,int32_t hi,int32_t *out,Error **errp){QList *a=qobject_to(QList,qdict_get(d,key));if(!a||qlist_size(a)!=count){error_setg(errp,"SCUMM_FULL: invalid dialog %s",key);return false;}const QListEntry *e;size_t i=0;QLIST_FOREACH_ENTRY(a,e){QNum *n=qobject_to(QNum,qlist_entry_obj(e));int64_t x;if(!n||n->kind==QNUM_DOUBLE||!qnum_get_try_int(n,&x)||x<lo||x>hi){error_setg(errp,"SCUMM_FULL: invalid dialog %s",key);return false;}out[i++]=(int32_t)x;}return true;}
void dialog_catalog_free(DialogContext *c){g_free(c);}
void dialog_declaration_free(DialogDeclaration *d){g_free(d);}
bool dialog_catalog_parse(const QDict *d,unsigned version,unsigned dialect,uint64_t epoch,const char hash[65],DialogDeclaration **out,Error **errp){
 ERRP_GUARD();if(!d||!out||!hash||version>2||dialect||qdict_size(d)!=20){error_setg(errp,"SCUMM_FULL: invalid dialog profile");return false;}
 QDict *m=qobject_to(QDict,qdict_get(d,"initial_message")),*u=qobject_to(QDict,qdict_get(d,"initial_ui"));if(!m||!u||qdict_size(m)!=17||qdict_size(u)!=13){error_setg(errp,"SCUMM_FULL: invalid dialog initial model");return false;}
 DialogProfile p={.version=version,.dialect=dialect};NarratorMessage message={.epoch=epoch};TextUIState ui={.epoch=epoch};int32_t top[TEXT_UI_MAX_STRIPS],bottom[TEXT_UI_MAX_STRIPS],v[4];int64_t x;
#define N(dict,key,lo,hi,dst) do{if(!number(dict,key,lo,hi,&x,errp))return false;dst=x;}while(0)
#define B(dict,key,dst) do{if(!flag(dict,key,&dst,errp))return false;}while(0)
 N(d,"schema_version",1,1,x);N(d,"maniac",0,1,p.maniac);N(d,"demo",0,1,p.demo);N(d,"old256",0,1,p.old256);N(d,"color16",0,1,p.color16);N(d,"platform_profile",1,2,p.platform_profile);N(d,"plain_ltr",1,1,p.plain_ltr);N(d,"plain_conversion",1,1,p.plain_conversion);N(d,"enhancements_disabled",1,1,p.enhancements_disabled);N(d,"translation_disabled",1,1,p.translation_disabled);
 N(d,"screen_width",1,32768,p.screen_width);N(d,"screen_top",INT32_MIN,INT32_MAX,p.screen_top);N(d,"screen_id",0,3,p.screen_id);N(d,"strip_count",1,TEXT_UI_MAX_STRIPS,p.strip_count);N(d,"screen_topline",INT32_MIN,INT32_MAX,p.screen_topline);N(d,"screen_height",1,INT32_MAX,p.screen_height);
 if(p.platform_profile==2&&(version!=2||!p.maniac)){error_setg(errp,"SCUMM_FULL: invalid dialog platform profile");return false;}
 if((p.screen_width&7)||p.strip_count!=p.screen_width/8){error_setg(errp,"SCUMM_FULL: dialog strip count conflicts with screen width");return false;}
 N(m,"generation",0,0,message.generation);N(m,"have_msg",0,255,message.have_msg);N(m,"talk_delay",INT16_MIN,INT16_MAX,message.talk_delay);N(m,"msg_count",0,255,message.msg_count);N(m,"buffer_pos",0,512,message.buffer_pos);N(m,"v1_talking_actor",0,255,message.v1_talking_actor);N(m,"renderer_start_left",INT32_MIN,INT32_MAX,message.renderer_start_left);N(m,"renderer_charset_id",0,0,message.renderer_charset_id);
 B(m,"keep_text",message.keep_text);B(m,"have_actor_speech_msg",message.have_actor_speech_msg);N(m,"charset_color",0,255,message.charset_color);N(m,"renderer_color",0,255,message.renderer_color);N(m,"string_slot_color",0,255,message.string_slot_color);N(m,"default_text_speed",0,UINT16_MAX,message.default_text_speed);B(m,"charset_disable_offsets_x",message.charset_disable_offsets_x);B(m,"renderer_center",message.renderer_center);B(m,"force_2byte_height",message.force_2byte_height);
 N(u,"generation",0,0,ui.generation);B(u,"has_mask",ui.has_mask);B(u,"post_gui_mask",ui.post_gui_mask);B(u,"first_char",ui.first_char);B(u,"focus_active",ui.focus_active);N(u,"text_screen",0,UINT16_MAX,ui.text_screen);N(u,"left",INT32_MIN,INT32_MAX,ui.left);N(u,"top",INT32_MIN,INT32_MAX,ui.top);N(u,"right",INT32_MIN,INT32_MAX,ui.right);N(u,"next_left",INT32_MIN,INT32_MAX,ui.next_left);N(u,"next_top",INT32_MIN,INT32_MAX,ui.next_top);
 if(!list(u,"text_rect",4,INT16_MIN,INT16_MAX,v,errp))return false;ui.text_rect=(TextUIRect){v[0],v[1],v[2],v[3]};if(!list(u,"focus",4,INT16_MIN,INT16_MAX,v,errp))return false;ui.focus=(TextUIRect){v[0],v[1],v[2],v[3]};
 if(!list(d,"initial_top",p.strip_count,0,p.screen_height,top,errp)||!list(d,"initial_bottom",p.strip_count,0,p.screen_height,bottom,errp))return false;
 for(unsigned i=0;i<64;i++)if(!((hash[i]>='0'&&hash[i]<='9')||(hash[i]>='a'&&hash[i]<='f'))){error_setg(errp,"SCUMM_FULL: invalid dialog catalog hash");return false;}if(hash[64]||(version==0&&!p.maniac)||message.keep_text||message.have_actor_speech_msg||ui.has_mask||ui.post_gui_mask){error_setg(errp,"SCUMM_FULL: invalid dialog initial model");return false;}
 memcpy(p.catalog_sha256,hash,65);DialogDeclaration *decl=g_new0(DialogDeclaration,1);decl->profile=p;decl->epoch=epoch;decl->message=message;decl->ui=ui;memcpy(decl->top,top,p.strip_count*sizeof *top);memcpy(decl->bottom,bottom,p.strip_count*sizeof *bottom);*out=decl;return true;
#undef N
#undef B
}

bool dialog_catalog_finalize(const DialogDeclaration *d,const AudioHeadlessAdapter *audio,const AudioHeadlessNativeConfig *config,const AudioTalkState *speech,bool resource_game_maniac,const FullActor *actor,DialogContext **out,Error **errp){ERRP_GUARD();if(!d||!out){error_setg(errp,"SCUMM_FULL: invalid dialog declaration");return false;}DialogContext *ctx=g_new0(DialogContext,1);DialogStatus status=dialog_init(ctx,&d->profile,d->epoch,&d->message,&d->ui,d->top,d->bottom,audio,config,speech,resource_game_maniac,actor);if(status!=DIALOG_OK){g_free(ctx);error_setg(errp,"SCUMM_FULL: dialog admission %s",status==DIALOG_AUDIO_DEPENDENCY?"audio dependency":"invalid model");return false;}*out=ctx;return true;}
