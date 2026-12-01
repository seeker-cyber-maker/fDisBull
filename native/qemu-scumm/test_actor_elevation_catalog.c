/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/actor_elevation_catalog.h"
#include <assert.h>
int main(void){ActorLogicActor actors[2]={0};FullActor actor={.version=2,.state={.actors=actors,.actor_count=2}};memset(actor.catalog_sha256,'a',64);char hash[65];memset(hash,'a',64);hash[64]=0;
 const char *json[]={"{\"elevation\":[-2147483648,2147483647]}","{\"elevation\":[0]}","{\"elevation\":[false,0]}","{\"elevation\":[1.0,0]}","{\"elevation\":[-2147483649,0]}","{\"elevation\":[2147483648,0]}","{\"elevation\":{}}"};
 for(unsigned i=0;i<sizeof json/sizeof json[0];i++){QObject *o=qobject_from_json(json[i],&error_abort);Error *err=NULL;ActorElevationContext *out=(void *)(uintptr_t)1;bool ok=actor_elevation_catalog_admit(qobject_to(QDict,o),&actor,hash,1,&out,&err);
 if(!i){assert(ok&&!err&&out->actors==&actor.state&&out->count==2&&out->current[0]==INT32_MIN&&out->current[1]==INT32_MAX);out->current[0]=7;assert(out->initial[0]==INT32_MIN);actor_elevation_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(o);}
 QObject *o=qobject_from_json(json[0],&error_abort);Error *err=NULL;ActorElevationContext *out=(void *)(uintptr_t)1;hash[0]='b';assert(!actor_elevation_catalog_admit(qobject_to(QDict,o),&actor,hash,1,&out,&err)&&err&&out==(void *)(uintptr_t)1);error_free(err);qobject_unref(o);return 0;}
