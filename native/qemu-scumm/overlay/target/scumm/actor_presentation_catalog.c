/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "actor_presentation_catalog.h"
void actor_presentation_catalog_free(ActorPresentationContext *c){if(c){g_free(c->current);g_free(c->initial);g_free(c);}}
bool actor_presentation_catalog_admit(const QDict *ctx,const ActorCostumeContext *costumes,
 ActorPresentationContext **out,Error **errp) {
 ERRP_GUARD();ActorPresentationContext *staged=NULL;bool ok=false;
 if(!ctx||!costumes||!costumes->current||!costumes->count||costumes->count>256||!out){
  error_setg(errp,"SCUMM_FULL: presentation requires costume state");return false;
 }
 QList *rows=qobject_to(QList,qdict_get(ctx,"costume_presentation"));
 if(!rows||qlist_size(rows)!=costumes->count){error_setg(errp,"SCUMM_FULL: invalid presentation rows");return false;}
 staged=g_new0(ActorPresentationContext,1);staged->count=costumes->count;
 staged->current=g_new0(ActorCostumePresentation,staged->count);staged->initial=g_new0(ActorCostumePresentation,staged->count);
 const QListEntry *entry;size_t i=0;QLIST_FOREACH_ENTRY(rows,entry){
  QDict *row=qobject_to(QDict,qlist_entry_obj(entry));uint64_t id;
  QNum *n=row?qobject_to(QNum,qdict_get(row,"id")):NULL;
  QBool *b=row?qobject_to(QBool,qdict_get(row,"need_bg_reset")):NULL;
  if(!n||!qnum_get_try_uint(n,&id)||id!=i||!b){error_setg(errp,"SCUMM_FULL: invalid presentation row");goto done;}
  staged->current[i].need_bg_reset=qbool_get_bool(b);staged->initial[i]=staged->current[i];i++;
 }
 *out=staged;staged=NULL;ok=true;
done:actor_presentation_catalog_free(staged);return ok;
}
