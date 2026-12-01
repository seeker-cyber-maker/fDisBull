/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "object_context_catalog.h"
#include "object_room_source.h"
static bool number(const QDict *d,const char *key,uint64_t max,uint64_t *v,Error **errp){QNum *n=qobject_to(QNum,qdict_get(d,key));if(!n||!qnum_get_try_uint(n,v)||*v>max){error_setg(errp,"SCUMM_FULL: invalid object context field %s",key);return false;}return true;}
static bool boolean(const QDict *d,const char *key,uint8_t *v,Error **errp){QBool *b=qobject_to(QBool,qdict_get(d,key));if(!b){error_setg(errp,"SCUMM_FULL: invalid object context boolean %s",key);return false;}*v=qbool_get_bool(b);return true;}
static bool hash(const QDict *d,const char *key,char out[65],Error **errp){QString *v=qobject_to(QString,qdict_get(d,key));const char *s=v?qstring_get_str(v):NULL;
 if(!s||!g_utf8_validate(s,-1,NULL)||strlen(s)!=64){error_setg(errp,"SCUMM_FULL: invalid object context hash %s",key);return false;}
 for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f'))){error_setg(errp,"SCUMM_FULL: invalid object context hash %s",key);return false;}memcpy(out,s,65);return true;}
typedef struct RoomMap {ObjectRoomSourceProfile profile;uint8_t occupied[256];bool used;} RoomMap;
typedef struct RoomMaps {RoomMap *items;size_t count;} RoomMaps;
static bool verify_room_span(const ObjectContextRowSpec *row,const FullResourceEntry *resource,void *opaque){
 RoomMaps *maps=opaque;for(size_t i=0;i<maps->count;i++){RoomMap *m=&maps->items[i];
  if(m->profile.resource_id==row->source.resource_id){m->used=true;return object_room_verify_obcd_span(row,resource,&m->profile);}}
 return false;
}
bool object_context_catalog_admit(const QDict *ctx,const FullResourceRuntime *resources,size_t count,
 FullResourceVerifyBytes verify,void *opaque,ObjectContextRuntime **out,Error **errp){
 ERRP_GUARD();if(!ctx||!resources||!resources->initialized||!verify||!out||*out||count>65536){error_setg(errp,"SCUMM_FULL: invalid object context authority");return false;}
 QString *schema=qobject_to(QString,qdict_get(ctx,"schema")),*dialect=qobject_to(QString,qdict_get(ctx,"dialect"));
 const char *schema_text=schema?qstring_get_str(schema):NULL,*dialect_text=dialect?qstring_get_str(dialect):NULL;
 static const char *const dialects[]={"classic","nes","c64"};uint64_t identity;
 if(!schema_text||!g_utf8_validate(schema_text,-1,NULL)||strcmp(schema_text,"fdisbull-scumm-object-context-1")||
    !dialect_text||!g_utf8_validate(dialect_text,-1,NULL)||resources->dialect>2||strcmp(dialect_text,dialects[resources->dialect])){
  error_setg(errp,"SCUMM_FULL: object context identity mismatch");return false;}
 if(!number(ctx,"version",2,&identity,errp))return false;
 if(identity!=resources->version){error_setg(errp,"SCUMM_FULL: object context version mismatch");return false;}
 if(!number(ctx,"initial_epoch",UINT64_MAX,&identity,errp))return false;
 if(identity!=resources->reset_epoch){error_setg(errp,"SCUMM_FULL: object context epoch mismatch");return false;}
 ObjectContextSpec s={.version=resources->version,.dialect=resources->dialect,.initial_epoch=resources->reset_epoch,.global_object_count=(int32_t)count};
 memcpy(s.catalog_sha256,resources->catalog_sha256,65);memcpy(s.expected_catalog_sha256,resources->catalog_sha256,65);
 uint64_t v;ObjectContextRowSpec *rows=NULL;int32_t *ids=NULL;RoomMaps maps={0};bool ok=false;
 if(!number(ctx,"global_object_count",65536,&v,errp)||v!=count){if(!*errp)error_setg(errp,"SCUMM_FULL: object table count mismatch");goto done;}
 if(!boolean(ctx,"old_bundle",&s.old_bundle,errp)||!boolean(ctx,"local_complete",&s.local_complete,errp)||!boolean(ctx,"inventory_complete",&s.inventory_complete,errp))goto done;
 QList *list=qobject_to(QList,qdict_get(ctx,"rows")),*inventory=qobject_to(QList,qdict_get(ctx,"inventory_ids"));
 if(!list||!inventory||qlist_size(list)>OBJECT_CONTEXT_MAX_ROWS||qlist_size(inventory)>OBJECT_CONTEXT_MAX_ROWS){error_setg(errp,"SCUMM_FULL: invalid object context rows");goto done;}
 s.row_count=qlist_size(list);s.inventory_capacity=qlist_size(inventory);
 rows=g_new0(ObjectContextRowSpec,s.row_count?s.row_count:1);ids=g_new0(int32_t,s.inventory_capacity?s.inventory_capacity:1);s.rows=s.row_count?rows:NULL;s.inventory_ids=s.inventory_capacity?ids:NULL;
 const QListEntry *e;unsigned i=0;QLIST_FOREACH_ENTRY(inventory,e){QNum *n=qobject_to(QNum,qlist_entry_obj(e));if(!n||!qnum_get_try_uint(n,&v)||v>65535){error_setg(errp,"SCUMM_FULL: invalid inventory id");goto done;}ids[i++]=(int32_t)v;if(v)s.inventory_count++;}
 i=0;QLIST_FOREACH_ENTRY(list,e){QDict *row=qobject_to(QDict,qlist_entry_obj(e));if(!row){error_setg(errp,"SCUMM_FULL: invalid object row");goto done;}ObjectContextRowSpec *r=&rows[i++];
#define N(d,k,max,target) do{if(!number(d,k,max,&v,errp))goto done;target=v;}while(0)
 N(row,"object_id",65535,r->object_id);N(row,"object_kind",OI_ACTOR,r->object_kind);N(row,"copy_kind",OBJECT_CONTEXT_INVENTORY,r->copy_kind);N(row,"slot",65535,r->slot);
 if(!boolean(row,"present",&r->present,errp)||!boolean(row,"floating",&r->floating,errp)||!boolean(row,"bytes_available",&r->bytes_available,errp))goto done;
 if(r->bytes_available){QDict *src=qobject_to(QDict,qdict_get(row,"source"));if(!src){error_setg(errp,"SCUMM_FULL: missing object source");goto done;}
  N(src,"version",2,r->source.version);N(src,"dialect",2,r->source.dialect);if(!boolean(src,"old_bundle",&r->source.old_bundle,errp))goto done;
  N(src,"resource_kind",UINT32_MAX,r->source.resource_kind);N(src,"resource_id",INT32_MAX,r->source.resource_id);N(src,"view_id",UINT64_MAX,r->source.view_id);
  N(src,"generation",UINT64_MAX,r->source.generation);N(src,"source_local_slot",65535,r->source.source_local_slot);N(src,"offset",UINT32_MAX,r->source.offset);N(src,"size",OBJECT_CONTEXT_MAX_OBCD_BYTES,r->source.size);
  if(!hash(src,"resource_sha256",r->source.resource_sha256,errp)||!hash(src,"span_sha256",r->source.span_sha256,errp))goto done;
 }else if(qdict_haskey(row,"source")){error_setg(errp,"SCUMM_FULL: source without object bytes");goto done;}
#undef N
 }
 QList *profiles=qobject_to(QList,qdict_get(ctx,"room_sources"));
 if(!profiles||qlist_size(profiles)>s.row_count){error_setg(errp,"SCUMM_FULL: invalid room source profiles");goto done;}
 maps.count=qlist_size(profiles);maps.items=g_new0(RoomMap,maps.count?maps.count:1);unsigned mi=0;int32_t prior=-1;
 QLIST_FOREACH_ENTRY(profiles,e){QDict *profile=qobject_to(QDict,qlist_entry_obj(e));if(!profile){error_setg(errp,"SCUMM_FULL: invalid room profile");goto done;}
  RoomMap *m=&maps.items[mi++];ObjectRoomSourceProfile *a=&m->profile;
#define P(k,max,target) do{if(!number(profile,k,max,&v,errp))goto done;target=v;}while(0)
  P("version",2,a->version);P("dialect",2,a->dialect);P("resource_kind",UINT32_MAX,a->resource_kind);P("resource_id",INT32_MAX,a->resource_id);
  P("view_id",UINT64_MAX,a->resource_view_id);P("generation",UINT64_MAX,a->resource_generation);P("local_slot_count",256,a->local_slot_count);
#undef P
  if(!boolean(profile,"old_bundle",&a->old_bundle,errp)||!boolean(profile,"local_slots_complete",&a->local_slots_complete,errp)||!hash(profile,"resource_sha256",a->resource_sha256,errp))goto done;
  QList *occupied=qobject_to(QList,qdict_get(profile,"local_slot_occupied"));
  if(a->version!=resources->version||a->dialect!=resources->dialect||(a->version!=1&&a->version!=2)||a->dialect!=0||!a->old_bundle||a->old_bundle!=s.old_bundle||a->resource_kind!=FULL_RESOURCE_ROOM||
     a->resource_id<=prior||a->local_slot_count<2||!a->local_slots_complete||!occupied||qlist_size(occupied)!=a->local_slot_count){error_setg(errp,"SCUMM_FULL: invalid room source profile identity");goto done;}
  prior=a->resource_id;const QListEntry *b;unsigned bi=0;QLIST_FOREACH_ENTRY(occupied,b){QNum *bit=qobject_to(QNum,qlist_entry_obj(b));if(!bit||!qnum_get_try_uint(bit,&v)||v>1){error_setg(errp,"SCUMM_FULL: invalid room occupancy bit");goto done;}m->occupied[bi++]=(uint8_t)v;}
  a->local_slot_occupied=m->occupied;a->verify_bytes=verify;a->verify_opaque=opaque;
 }
 ObjectContextStatus status=object_context_admit(&s,resources,verify,opaque,verify_room_span,&maps,out);
 if(status!=OBJECT_CONTEXT_OK){error_setg(errp,"SCUMM_FULL: object context admission failed (%d)",status);goto done;}
 for(size_t k=0;k<maps.count;k++)if(!maps.items[k].used){object_context_free(*out);*out=NULL;error_setg(errp,"SCUMM_FULL: unused room source profile");goto done;}ok=true;
done:g_free(maps.items);g_free(rows);g_free(ids);return ok;
}
