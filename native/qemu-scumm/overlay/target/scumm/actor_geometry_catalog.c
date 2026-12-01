/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qnum.h"
#include "actor_geometry_catalog.h"
static bool number(const QDict *d,const char *key,uint64_t max,uint64_t *out,Error **e) {
 QNum *n=qobject_to(QNum,qdict_get(d,key));
 if(!n||!qnum_get_try_uint(n,out)||*out>max){error_setg(e,"SCUMM_FULL: invalid geometry field %s",key);return false;}
 return true;
}
static void hex(const uint8_t *src,char out[65]) {
 static const char h[]="0123456789abcdef";
 for(unsigned i=0;i<32;i++){out[2*i]=h[src[i]>>4];out[2*i+1]=h[src[i]&15];}out[64]=0;
}
bool actor_geometry_catalog_admit(const QDict *ctx,const FullActor *actor,const FullResourceRuntime *resources,
 ActorGeometryVerifyRoom verify,void *opaque,ActorGeometryContext **out,Error **errp) {
 ERRP_GUARD();uint64_t room,id,generation;
 if(!ctx||!actor||!resources||!resources->initialized||!verify||!out||(actor->version!=1&&actor->version!=2)||
    actor->dialect!=ACTOR_LOGIC_CLASSIC||!actor->state.room_context_known){
  error_setg(errp,"SCUMM_FULL: geometry requires classic v1/v2 actor and resource contexts");return false;
 }
 QDict *geometry=qobject_to(QDict,qdict_get(ctx,"geometry"));
 if(!geometry){error_setg(errp,"SCUMM_FULL: geometry must be an object");return false;}
 if(!number(geometry,"room_id",127,&room,errp)||!number(geometry,"resource_id",127,&id,errp)||
    !number(geometry,"room_generation",UINT64_MAX,&generation,errp))return false;
 if(!room||room!=id||room!=actor->state.current_room||!generation){
  error_setg(errp,"SCUMM_FULL: geometry room identity mismatch");return false;
 }
 const FullResourceEntry *entry=NULL;
 for(size_t i=0;i<resources->catalog.entry_count;i++) {
  const FullResourceEntry *x=&resources->catalog.entries[i];
  if(x->kind==FULL_RESOURCE_ROOM&&x->id==(int32_t)id){entry=x;break;}
 }
 if(!entry||entry->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!entry->resident||!entry->bytes||
    !entry->identity.view_id||entry->identity.view_id>UINT32_MAX||!entry->identity.generation||entry->size<28){
  error_setg(errp,"SCUMM_FULL: geometry room resource unavailable");return false;
 }
 char hash[65];hex(entry->identity.sha256,hash);size_t offset=entry->bytes[21];
 if(offset<28||offset>=entry->size){error_setg(errp,"SCUMM_FULL: invalid geometry table offset");return false;}
 size_t count=entry->bytes[offset];
 if(count>(entry->size-offset-1)/8){error_setg(errp,"SCUMM_FULL: truncated geometry table");return false;}
 uint8_t flags[255];for(size_t i=0;i<count;i++)flags[i]=entry->bytes[offset+1+8*i+7];
 ActorGeometryRequest q={.version=actor->version,.dialect=ACTOR_LOGIC_CLASSIC,.room=(uint8_t)room,
                         .room_generation=generation,.box_count=count};memcpy(q.room_sha256,hash,65);
 ActorGeometryPlayerContext player={.game=ACTOR_GAME_OTHER,.range_known=true,.range_first=0,.range_last=0};
 ActorGeometryBox boxes[255];ActorGeometryCatalog checked;
 if(actor_geometry_from_room(&q,entry->bytes,entry->size,verify,opaque,flags,count,&player,boxes,255,&checked)!=ACTOR_GEOMETRY_OK){
  error_setg(errp,"SCUMM_FULL: malformed or unverified room geometry");return false;
 }
 ActorGeometryContext *result=g_new0(ActorGeometryContext,1);
 result->room=room;result->resource_id=id;result->resource_view_id=entry->identity.view_id;
 result->room_generation=generation;result->resource_generation=entry->identity.generation;
 result->box_count=count;memcpy(result->resource_sha256,hash,65);
 memcpy(result->flags,flags,count);memcpy(result->initial_flags,flags,count);*out=result;return true;
}
