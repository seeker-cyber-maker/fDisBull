/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "v0_bitvars_catalog.h"
void v0_bits_catalog_free(V0BitsDeclaration *d){g_free(d);}
bool v0_bits_catalog_parse(const QDict *dict,uint8_t version,uint8_t dialect,V0BitsDeclaration **out,Error **errp){
 ERRP_GUARD();V0BitsDeclaration *decl=NULL;
 if(!dict||!out||version!=0||dialect!=SCUMM_DIALECT_CLASSIC||qdict_size(dict)!=2)goto invalid;
 QString *profile=qobject_to(QString,qdict_get(dict,"profile"));QList *initial=qobject_to(QList,qdict_get(dict,"initial"));
 if(!profile||strcmp(qstring_get_str(profile),"classic_int32_shift_1")||!initial||qlist_size(initial)!=V0_BITS_BYTES)goto invalid;
 decl=g_try_new0(V0BitsDeclaration,1);if(!decl){error_setg(errp,"SCUMM_FULL: v0 bitvars catalog allocation failed");return false;}
 const QListEntry *entry;unsigned i=0;QLIST_FOREACH_ENTRY(initial,entry){QNum *num=qobject_to(QNum,qlist_entry_obj(entry));int64_t value;if(!num||!qnum_get_try_int(num,&value)||value<0||value>255)goto invalid;decl->initial[i++]=(uint8_t)value;}
 *out=decl;return true;
invalid:g_free(decl);error_setg(errp,"SCUMM_FULL: invalid v0 bitvars context declaration");return false;
}
