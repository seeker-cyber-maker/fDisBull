/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "actor_elevation_catalog.h"
void actor_elevation_catalog_free(ActorElevationContext *c){g_free(c);}
bool actor_elevation_catalog_admit(const QDict *ctx,FullActor *actor,const char hash[65],uint64_t epoch,ActorElevationContext **out,Error **errp){
 ERRP_GUARD();if(!ctx||!actor||!actor->state.actors||!hash||!out||!epoch||actor->version<1||actor->version>2||actor->state.actor_count<1||actor->state.actor_count>256||memcmp(actor->catalog_sha256,hash,65)){error_setg(errp,"SCUMM_FULL: elevation requires bound actor profile");return false;}
 QList *rows=qobject_to(QList,qdict_get(ctx,"elevation"));size_t count=actor->state.actor_count;
 if(!rows||qlist_size(rows)!=count){error_setg(errp,"SCUMM_FULL: invalid elevation vector");return false;}
 int32_t values[256];size_t i=0;const QListEntry *entry;
 QLIST_FOREACH_ENTRY(rows,entry){QNum *n=qobject_to(QNum,qlist_entry_obj(entry));int64_t v;
  if(!n||!qnum_get_try_int(n,&v)||v<INT32_MIN||v>INT32_MAX){error_setg(errp,"SCUMM_FULL: invalid elevation value");return false;}values[i++]=(int32_t)v;}
 ActorElevationContext *next=g_new0(ActorElevationContext,1);
 if(!actor_elevation_init(next,&actor->state,actor->version,actor->dialect,hash,values,count,epoch)){g_free(next);error_setg(errp,"SCUMM_FULL: invalid elevation binding");return false;}
 *out=next;return true;
}
