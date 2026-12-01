/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/actor_show_scale_catalog.h"
#include <assert.h>
int main(void){ActorCostumeLive live[2]={{0}};ActorCostumeContext c={.count=2,.current=live};
 const char *json[]={"{\"show_scale\":[{\"id\":0,\"scale_x\":0,\"scale_y\":255},{\"id\":1,\"scale_x\":42,\"scale_y\":128}]}","{\"show_scale\":[{\"id\":0,\"scale_x\":0,\"scale_y\":255},{\"id\":0,\"scale_x\":42,\"scale_y\":128}]}","{\"show_scale\":[{\"id\":0,\"scale_x\":true,\"scale_y\":255},{\"id\":1,\"scale_x\":42,\"scale_y\":128}]}","{\"show_scale\":[{\"id\":0,\"scale_x\":256,\"scale_y\":255},{\"id\":1,\"scale_x\":42,\"scale_y\":128}]}"};
 for(unsigned i=0;i<4;i++){QObject *o=qobject_from_json(json[i],&error_abort);Error *err=NULL;ActorShowScaleContext *out=(void *)(uintptr_t)1;bool ok=actor_show_scale_catalog_admit(qobject_to(QDict,o),&c,&out,&err);
 if(!i){uint8_t b[8];assert(ok&&!err&&out->count==2&&actor_show_scale_snapshot_encode(out->current,2,b,sizeof b));assert(b[0]==2&&b[4]==0&&b[5]==255&&b[6]==42&&b[7]==128);out->current[1].x=0;assert(out->initial[1].x==42);actor_show_scale_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(o);}puts("actor show scale catalog passed");}
