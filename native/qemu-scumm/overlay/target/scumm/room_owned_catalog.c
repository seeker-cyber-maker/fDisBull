/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "room_owned_catalog.h"
static bool num(const QDict *d,const char *key,int64_t lo,int64_t hi,int64_t *out){QNum *n=qobject_to(QNum,qdict_get(d,key));int64_t v;if(!n||!qnum_get_try_int(n,&v)||v<lo||v>hi)return false;*out=v;return true;}
static bool array(const QDict *d,const char *key,void *out,size_t count,bool wide){QList *l=qobject_to(QList,qdict_get(d,key));if(!l||qlist_size(l)!=count)return false;size_t i=0;const QListEntry *e;QLIST_FOREACH_ENTRY(l,e){int64_t v;QNum *n=qobject_to(QNum,qlist_entry_obj(e));if(!n||!qnum_get_try_int(n,&v)||v<0||v>(wide?65535:255))return false;if(wide)((uint16_t *)out)[i++]=(uint16_t)v;else ((uint8_t *)out)[i++]=(uint8_t)v;}return true;}
void room_owned_catalog_free(RoomOwnedContext *c){g_free(c);}
bool room_owned_catalog_admit(const QDict *d,FullActor *a,const char hash[65],uint64_t epoch,RoomOwnedContext **out,Error **errp){
 ERRP_GUARD();RoomOwnedState s={0};int64_t v;
 if(!d||!a||!hash||!out||!epoch||a->version<1||a->version>2||a->dialect!=ACTOR_LOGIC_CLASSIC||(a->game!=FULL_ACTOR_MANIAC&&a->game!=FULL_ACTOR_ZAK)||memcmp(a->catalog_sha256,hash,65) )goto invalid;
 QString *profile=qobject_to(QString,qdict_get(d,"profile")),*game=qobject_to(QString,qdict_get(d,"game"));
 if(!profile||!game||strcmp(qstring_get_str(game),a->game==FULL_ACTOR_MANIAC?"maniac":"zak"))goto invalid;
 uint8_t room_profile;
 if(!strcmp(qstring_get_str(profile),"classic_dos_small_header_non_he_maniac_zak")&&qdict_size(d)==19)room_profile=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK;
 else if(!strcmp(qstring_get_str(profile),"classic_amiga_v2_small_header_non_he_maniac")&&qdict_size(d)==20&&a->version==2&&a->game==FULL_ACTOR_MANIAC)room_profile=ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC;
 else goto invalid;
#define N(k,field,lo,hi) do{if(!num(d,k,lo,hi,&v))goto invalid;s.field=v;}while(0)
 N("room_resource",room_resource,0,INT32_MAX);N("room_object_count",room_object_count,0,INT32_MAX);N("palette_dirty_min",palette_dirty_min,INT32_MIN,INT32_MAX);N("palette_dirty_max",palette_dirty_max,INT32_MIN,INT32_MAX);N("palette_changed_counter",palette_changed_counter,INT32_MIN,INT32_MAX);
 N("entry_offset",entry_offset,0,UINT32_MAX);N("exit_offset",exit_offset,0,UINT32_MAX);
 if(room_profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC){N("do_effect",do_effect,0,1);}
 N("full_redraw",full_redraw,0,1);N("screen_effect_flag",screen_effect_flag,0,1);N("new_effect",new_effect,0,255);N("switch_effect",switch_effect,0,255);N("switch_effect2",switch_effect2,0,255);N("shadow_present",shadow_present,0,1);
#undef N
 if(!array(d,"room_palette",s.room_palette,256,false)||!array(d,"shadow_palette",s.shadow_palette,256,false)||!array(d,"main_top",s.main_top,81,true)||!array(d,"main_bottom",s.main_bottom,81,true))goto invalid;
 RoomOwnedContext *next=g_new0(RoomOwnedContext,1);if(!room_owned_init(next,a->version,room_profile,hash,&a->state,&s,epoch)){g_free(next);goto invalid;}*out=next;return true;
invalid:error_setg(errp,"SCUMM_FULL: invalid room owned context");return false;
}
