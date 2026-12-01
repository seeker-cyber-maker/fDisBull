/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "actor_v0_catalog.h"
#include <assert.h>
static QDict *context(int repeat,bool bad_history) {
 const char *a16="[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]";
 const char *a8="[0,0,0,0,0,0,0,0]",*b8="[false,false,false,false,false,false,false,false]";
 g_autofree char *row0=g_strdup_printf("{\"id\":0,\"costume\":{\"needs_init\":false,\"anim_type\":%s,"
  "\"anim_counter\":0,\"sound_counter\":0,\"sound_pos\":0,\"stopped\":0,\"current\":%s,\"start\":%s,"
  "\"end\":%s,\"frame\":%s,\"command\":1,\"new_command\":2,\"repeat_new\":%s,\"flipped\":%s},"
  "\"walk\":{\"queue\":%s,\"index\":0,\"history\":[],\"new_box_entered\":false}}",a16,a16,a16,a16,a16,a8,b8,a16);
 g_autofree char *row1=g_strdup_printf("{\"id\":1,\"costume\":{\"needs_init\":false,\"anim_type\":%s,"
  "\"anim_counter\":0,\"sound_counter\":0,\"sound_pos\":0,\"stopped\":0,\"current\":%s,\"start\":%s,"
  "\"end\":%s,\"frame\":%s,\"command\":1,\"new_command\":2,\"anim_repeat\":%d,\"repeat_new\":%s,\"flipped\":%s},"
  "\"walk\":{\"queue\":%s,\"index\":0,\"history\":%s,\"new_box_entered\":false}}",a16,a16,a16,a16,a16,repeat,a8,b8,a16,bad_history?"[true]":"[]");
 g_autofree char *json=g_strdup_printf("{\"v0_state\":[%s,%s]}",row0,row1);
 QDict *dict=qobject_to(QDict,qobject_from_json(json,&error_abort));assert(dict);return dict;
}
int main(void) {
 ActorLogicActor actors[2]={{0}};actors[1].anim_repeat=-1;FullActor actor={.version=0,.dialect=ACTOR_LOGIC_CLASSIC};
 actor.state.actors=actors;actor.state.actor_count=2;ActorV0Context *out=NULL;Error *err=NULL;QDict *ctx=context(-1,false);
 assert(actor_v0_catalog_admit(ctx,&actor,&out,&err)&&out&&!err&&out->current[1].costume.anim_repeat==-1);
 actor_v0_catalog_free(out);qobject_unref(ctx);
 for(unsigned i=0;i<2;i++) {
  ctx=context(i==0?1:-1,i==1);out=(ActorV0Context *)(uintptr_t)1;err=NULL;
  assert(!actor_v0_catalog_admit(ctx,&actor,&out,&err)&&out==(ActorV0Context *)(uintptr_t)1&&err);
  error_free(err);qobject_unref(ctx);
 }
 puts("v0 actor catalog tests passed");
}
