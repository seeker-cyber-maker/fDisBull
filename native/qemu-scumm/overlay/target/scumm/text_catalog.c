/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "text_catalog.h"
static bool number(const QDict *d,const char *key,int64_t lo,int64_t hi,int64_t *out,Error **errp){QNum *n=qobject_to(QNum,qdict_get(d,key));if(!n||!qnum_get_try_int(n,out)||*out<lo||*out>hi){error_setg(errp,"SCUMM_FULL: invalid text %s",key);return false;}return true;}
static bool flag(const QDict *d,const char *key,bool *out,Error **errp){QBool *b=qobject_to(QBool,qdict_get(d,key));if(!b){error_setg(errp,"SCUMM_FULL: invalid text %s",key);return false;}*out=qbool_get_bool(b);return true;}
void text_catalog_free(TextPrintContext *c){g_free(c);}
bool text_catalog_admit(const QDict *d,unsigned version,unsigned dialect,uint64_t epoch,const char hash[65],TextPrintContext **out,Error **errp){
 ERRP_GUARD();if(!d||!out||!hash||version>2||dialect!=TEXT_CLASSIC||qdict_size(d)!=11){error_setg(errp,"SCUMM_FULL: invalid text profile");return false;}
 for(unsigned i=0;i<64;i++)if(!((hash[i]>='0'&&hash[i]<='9')||(hash[i]>='a'&&hash[i]<='f'))){error_setg(errp,"SCUMM_FULL: invalid text catalog hash");return false;}if(hash[64]){error_setg(errp,"SCUMM_FULL: invalid text catalog hash");return false;}
 TextPrintContext *c=g_new0(TextPrintContext,1);int64_t n;bool center,overhead;
#define N(key,lo,hi,dst) do{if(!number(d,key,lo,hi,&n,errp))goto bad;dst=n;}while(0)
#define B(key,dst) do{if(!flag(d,key,&dst,errp))goto bad;}while(0)
 B("plain_conversion_profile",c->plain_conversion_profile);B("enhancements_disabled",c->enhancements_disabled);B("translation_disabled",c->translation_disabled);
 B("center",center);B("overhead",overhead);
 if(!c->plain_conversion_profile||!c->enhancements_disabled||!c->translation_disabled){error_setg(errp,"SCUMM_FULL: text conversion profile unavailable");goto bad;}
 QString *initial=qobject_to(QString,qdict_get(d,"charset_initial"));if(!initial||strcmp(qstring_get_str(initial),"zero")){error_setg(errp,"SCUMM_FULL: invalid initial charset model");goto bad;}
 N("screen_width",1,32768,c->screen_width);N("actor_to_print",0,255,c->current.actor_to_print);
 N("xpos",INT16_MIN,INT16_MAX,c->current.xpos);N("ypos",INT16_MIN,INT16_MAX,c->current.ypos);N("right",INT16_MIN,INT16_MAX,c->current.right);
 c->current.center=center;c->current.overhead=overhead;c->current.epoch=epoch;c->initial=c->current;memcpy(c->catalog_sha256,hash,65);*out=c;return true;
bad:text_catalog_free(c);return false;
#undef N
#undef B
}
