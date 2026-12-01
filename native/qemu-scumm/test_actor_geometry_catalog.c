/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/actor_geometry_catalog.h"
#include <assert.h>
static uint8_t raw[39];
static bool verify(const uint8_t *p,size_t n,const char *sha,void *opaque) {
 (void)opaque;return n==sizeof raw&&sha[0]=='c'&&!memcmp(p,raw,n);
}
int main(void) {
 raw[0]=39;raw[21]=28;raw[28]=1;const uint8_t box[]={10,20,10,20,10,20,0,0xa0};memcpy(raw+29,box,8);
 ActorLogicActor actors[2]={{0}};FullActor actor={.version=2,.dialect=ACTOR_LOGIC_CLASSIC};
 actor.state=(ActorLogicState){.actors=actors,.actor_count=2,.room_context_known=true,.current_room=4};
 FullResourceEntry resource={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,
  .resident=1,.bytes=raw,.size=39,.identity={.view_id=1u<<29,.generation=5}};memset(resource.identity.sha256,0xcc,32);
 FullResourceRuntime runtime={.initialized=true};runtime.catalog.entries=&resource;runtime.catalog.entry_count=1;
 QDict *input=qobject_to(QDict,qobject_from_json("{\"geometry\":{\"room_id\":4,\"resource_id\":4,\"room_generation\":2}}",&error_abort));
 ActorGeometryContext *out=NULL;Error *err=NULL;
 assert(actor_geometry_catalog_admit(input,&actor,&runtime,verify,NULL,&out,&err));
 assert(out&&!err&&out->room==4&&out->box_count==1&&out->flags[0]==0xa0&&out->initial_flags[0]==0xa0);
 g_free(out);out=NULL;actor.version=1;
 assert(actor_geometry_catalog_admit(input,&actor,&runtime,verify,NULL,&out,&err));
 assert(out&&!err&&out->box_count==1&&out->flags[0]==0xa0);g_free(out);
 out=(ActorGeometryContext *)(uintptr_t)1;resource.resident=0;
 assert(!actor_geometry_catalog_admit(input,&actor,&runtime,verify,NULL,&out,&err));
 assert(out==(ActorGeometryContext *)(uintptr_t)1&&err);error_free(err);qobject_unref(input);
 puts("actor geometry catalog tests passed");
}
