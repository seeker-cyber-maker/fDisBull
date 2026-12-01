/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/actor_costume_catalog.h"
#include <assert.h>
static QDict *make_context(unsigned second_id,bool feature,bool bad_array,bool bad_bool) {
 const char *a16="[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]";
 const char *shorter="[0]";
 g_autofree char *r0=g_strdup_printf("{\"id\":0,\"needs_init\":false,\"anim_counter\":0,\"sound_counter\":0,"
  "\"sound_pos\":0,\"stopped\":0,\"anim_progress\":0,\"frame_byte\":0,\"anim_type\":%s,"
  "\"current\":%s,\"start\":%s,\"end\":%s,\"frame\":%s}",a16,a16,a16,a16,a16);
 g_autofree char *r1=g_strdup_printf("{\"id\":%u,\"needs_init\":%s,\"anim_counter\":4,\"sound_counter\":1,"
  "\"sound_pos\":2,\"stopped\":3,\"anim_progress\":5,\"frame_byte\":6,\"anim_type\":%s,"
  "\"current\":%s,\"start\":%s,\"end\":%s,\"frame\":%s}",second_id,bad_bool?"1":"true",a16,
  bad_array?shorter:a16,a16,a16,a16);
 g_autofree char *json=g_strdup_printf("{\"old_bundle_no_new_costumes\":%s,\"costume_state\":[%s,%s]}",
  feature?"true":"false",r0,r1);
 QObject *obj=qobject_from_json(json,&error_abort);QDict *dict=qobject_to(QDict,obj);assert(dict);return dict;
}
int main(void) {
 ActorLogicActor actors[2]={{0}};FullActor actor={.snapshot_version=2};actor.state.actors=actors;actor.state.actor_count=2;
 uint16_t palette[512]={0};ActorCostumeContext *out=NULL;Error *err=NULL;QDict *ctx=make_context(1,true,false,false);
 assert(actor_costume_catalog_admit(ctx,&actor,palette,512,&out,&err));assert(!err&&out&&out->count==2);
 assert(out->current[1].data.needs_init&&out->current[1].data.anim_counter==4&&out->current[1].anim_progress==5&&out->current[1].frame_byte==6);
 uint8_t bytes[310];assert(actor_costume_live_snapshot_size(2)==sizeof bytes);
 assert(actor_costume_live_snapshot_encode(out->current,2,bytes,sizeof bytes));
 assert(bytes[0]==2 && bytes[157]==1 && bytes[157+151]==5 && bytes[157+152]==6);
 actor_costume_catalog_free(out);qobject_unref(ctx);
 for(unsigned i=0;i<4;i++) {
  out=(ActorCostumeContext *)(uintptr_t)1;err=NULL;ctx=make_context(i==0?0:1,i!=1,i==2,i==3);
  assert(!actor_costume_catalog_admit(ctx,&actor,palette,512,&out,&err));
  assert(out==(ActorCostumeContext *)(uintptr_t)1&&err);error_free(err);qobject_unref(ctx);
 }
 puts("actor costume catalog tests passed");
}
