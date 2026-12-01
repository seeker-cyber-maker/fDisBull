/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/actor_presentation_catalog.h"
#include <assert.h>
int main(void) {
 ActorCostumeLive live[2]={{0}}; ActorCostumeContext costumes={.count=2,.current=live};
 const char *cases[]={"{\"costume_presentation\":[{\"id\":0,\"need_bg_reset\":false},{\"id\":1,\"need_bg_reset\":true}]}","{\"costume_presentation\":[{\"id\":0,\"need_bg_reset\":false},{\"id\":0,\"need_bg_reset\":true}]}","{\"costume_presentation\":[{\"id\":0,\"need_bg_reset\":0},{\"id\":1,\"need_bg_reset\":true}]}","{\"costume_presentation\":[]}"};
 for(unsigned i=0;i<4;i++){QObject *obj=qobject_from_json(cases[i],&error_abort); Error *err=NULL; ActorPresentationContext *out=(void *)(uintptr_t)1;
 bool ok=actor_presentation_catalog_admit(qobject_to(QDict,obj),&costumes,&out,&err);
 if(!i){assert(ok&&!err&&out->count==2&&!out->current[0].need_bg_reset&&out->initial[1].need_bg_reset);out->current[1].need_bg_reset=false;assert(out->initial[1].need_bg_reset);actor_presentation_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(obj);}
 puts("actor presentation catalog tests passed");return 0;
}
