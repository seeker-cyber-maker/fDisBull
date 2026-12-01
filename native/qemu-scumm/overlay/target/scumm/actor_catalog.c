/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "actor_catalog.h"

static bool integer(const QDict *row,const char *name,int64_t low,int64_t high,int64_t *value,Error **errp)
{
 QNum *number=qobject_to(QNum,qdict_get(row,name));
 if(!number || !qnum_get_try_int(number,value) || *value<low || *value>high){error_setg(errp,"SCUMM_FULL: invalid actor field %s",name);return false;}
 return true;
}
static bool boolean(const QDict *row,const char *name,bool *value,Error **errp)
{
 QBool *item=qobject_to(QBool,qdict_get(row,name));
 if(!item){error_setg(errp,"SCUMM_FULL: invalid actor field %s",name);return false;}
 *value=qbool_get_bool(item);return true;
}
bool scumm_actor_catalog_load(const QDict *catalog,unsigned version,unsigned dialect,const char *catalog_hash,FullActor *actor,bool *enabled,uint16_t **palette,uint16_t **initial_palette,size_t *palette_count,ActorNameEntry **names,uint8_t **stand_frames,uint16_t **walk_scripts,Error **errp)
{
 *enabled=false;*palette=NULL;*initial_palette=NULL;*palette_count=0;*names=NULL;*stand_frames=NULL;*walk_scripts=NULL;
 if(!qdict_haskey(catalog,"actor_context"))return true;
 QDict *context=qobject_to(QDict,qdict_get(catalog,"actor_context"));
 if(!context){error_setg(errp,"SCUMM_FULL: actor_context must be an object");return false;}
 QString *game_value=qobject_to(QString,qdict_get(context,"game"));
 if(!game_value){error_setg(errp,"SCUMM_FULL: actor game profile required");return false;}
 const char *game=qstring_get_str(game_value);FullActorConfig config={.version=version,.dialect=dialect};
 if(!strcmp(game,"maniac"))config.game=FULL_ACTOR_MANIAC;
 else if(!strcmp(game,"zak"))config.game=FULL_ACTOR_ZAK;
 else if(!strcmp(game,"other"))config.game=FULL_ACTOR_OTHER;
 else{error_setg(errp,"SCUMM_FULL: unknown actor game profile");return false;}
 int64_t count,current_room,ego_actor,color,snapshot_version=1;
 if(qdict_haskey(context,"snapshot_version") && !integer(context,"snapshot_version",1,2,&snapshot_version,errp))return false;
 config.snapshot_version=snapshot_version;
 if(!integer(context,"actor_count",1,256,&count,errp)||!integer(context,"current_room",0,255,&current_room,errp)||
    !integer(context,"ego_actor",0,255,&ego_actor,errp)||!integer(context,"default_talk_color",0,255,&color,errp)||
    !boolean(context,"maniac_v2_demo",&config.maniac_v2_demo,errp)||!boolean(context,"room_known",&config.room_known,errp)||
    !boolean(context,"ego_known",&config.ego_known,errp)||!boolean(context,"ego_positioned",&config.ego_positioned,errp))return false;
 if(config.ego_known && ego_actor>=count){error_setg(errp,"SCUMM_FULL: actor ego is outside catalog");return false;}
 QList *rows=qobject_to(QList,qdict_get(context,"actors"));
 if(!rows || qlist_size(rows)!=(size_t)count){error_setg(errp,"SCUMM_FULL: actor rows must cover catalog");return false;}
 FullActorEntry *entries=g_new0(FullActorEntry,count);ActorLogicActor *current=g_new0(ActorLogicActor,count),*initial=g_new0(ActorLogicActor,count);
 const QListEntry *item;unsigned index=0;bool ok=false;uint16_t *colors=NULL,*initial_colors=NULL,*scripts=NULL;uint8_t *frames=NULL;
 QLIST_FOREACH_ENTRY(rows,item){
  QDict *row=qobject_to(QDict,qlist_entry_obj(item));int64_t value;
  if(!row){error_setg(errp,"SCUMM_FULL: actor row must be an object");goto done;}
  ActorLogicActor *a=&entries[index].actor;
#define FIELD(name,low,high) do{if(!integer(row,#name,low,high,&value,errp))goto done;a->name=value;}while(0)
#define BOOL_FIELD(name) do{if(!boolean(row,#name,&a->name,errp))goto done;}while(0)
  if(!integer(row,"id",0,255,&value,errp))goto done;
  if(value!=index){error_setg(errp,"SCUMM_FULL: actor IDs must be ordered");goto done;}
  entries[index].id=index;
  FIELD(sound,0,65535);FIELD(talk_color,0,255);FIELD(speaking,0,255);FIELD(anim_repeat,-128,127);
  FIELD(x,-32768,32767);FIELD(y,-32768,32767);FIELD(facing,0,359);FIELD(target_facing,0,359);
  FIELD(room,0,255);FIELD(moving,0,255);FIELD(costume,0,snapshot_version==2?65535:255);BOOL_FIELD(visible);BOOL_FIELD(ignore_turns);BOOL_FIELD(need_redraw);
  QNum *generation=qobject_to(QNum,qdict_get(row,"generation"));uint64_t gen;
  if(!generation || !qnum_get_try_uint(generation,&gen)){error_setg(errp,"SCUMM_FULL: invalid actor generation");goto done;}a->generation=gen;
  FIELD(walkbox,0,255);FIELD(walk_dest_box,0,255);FIELD(walk_current_box,0,255);
  FIELD(walk_dest_x,-32768,32767);FIELD(walk_dest_y,-32768,32767);FIELD(walk_dest_dir,-32768,32767);FIELD(walk_point3_x,-32768,32767);
#undef FIELD
#undef BOOL_FIELD
  index++;
 }
 if(qdict_haskey(context,"palette")){
  QList *palette_rows=qobject_to(QList,qdict_get(context,"palette"));size_t total=(size_t)count*256;
  if(!palette_rows || qlist_size(palette_rows)!=total){error_setg(errp,"SCUMM_FULL: invalid actor palette length");goto done;}
  colors=g_new0(uint16_t,total);initial_colors=g_new0(uint16_t,total);size_t n=0;const QListEntry *color_entry;
  QLIST_FOREACH_ENTRY(palette_rows,color_entry){
   QNum *number=qobject_to(QNum,qlist_entry_obj(color_entry));uint64_t value;
   if(!number || !qnum_get_try_uint(number,&value) || value>65535){error_setg(errp,"SCUMM_FULL: invalid actor palette value");goto done;}
   colors[n]=initial_colors[n]=value;n++;
  }
  *palette_count=total;
 }
 if(qdict_haskey(context,"animation")){
  QList *animation=qobject_to(QList,qdict_get(context,"animation"));
  if(!animation || qlist_size(animation)!=(size_t)count){error_setg(errp,"SCUMM_FULL: invalid actor animation context");goto done;}
  frames=g_new0(uint8_t,count);scripts=g_new0(uint16_t,count);unsigned n=0;const QListEntry *animation_entry;
  QLIST_FOREACH_ENTRY(animation,animation_entry){
   QDict *row=qobject_to(QDict,qlist_entry_obj(animation_entry));int64_t id,frame,script;
   if(!row){error_setg(errp,"SCUMM_FULL: actor animation row must be an object");goto done;}
   if(!integer(row,"id",0,255,&id,errp)||!integer(row,"stand_frame",0,255,&frame,errp)||!integer(row,"walk_script",0,65535,&script,errp))goto done;
   if(id!=n){error_setg(errp,"SCUMM_FULL: actor animation IDs must be ordered");goto done;}
   frames[n]=frame;scripts[n]=script;n++;
  }
 }
 bool names_enabled=false;
 if(qdict_haskey(context,"names_enabled")){
  bool translated=false;
  if(!boolean(context,"names_enabled",&names_enabled,errp))goto done;
  if(names_enabled && (!boolean(context,"name_translation",&translated,errp) || translated)){
   if(translated)error_setg(errp,"SCUMM_FULL: translated actor names unavailable");goto done;
  }
 }else if(qdict_haskey(context,"name_translation")){error_setg(errp,"SCUMM_FULL: name translation requires names_enabled");goto done;}
 config.count=count;config.entries=entries;config.current_room=current_room;config.ego_actor=ego_actor;config.default_talk_color=color;
 g_strlcpy(config.catalog_sha256,catalog_hash,sizeof(config.catalog_sha256));
 if(!full_actor_init(actor,&config,current,initial,count)){error_setg(errp,"SCUMM_FULL: invalid actor context");goto done;}
 if(names_enabled)*names=g_new0(ActorNameEntry,count);
 *palette=colors;*initial_palette=initial_colors;colors=initial_colors=NULL;
 *stand_frames=frames;*walk_scripts=scripts;frames=NULL;scripts=NULL;
 *enabled=true;ok=true;
done:
 g_free(entries);g_free(colors);g_free(initial_colors);g_free(frames);g_free(scripts);if(!ok){g_free(current);g_free(initial);}return ok;
}
