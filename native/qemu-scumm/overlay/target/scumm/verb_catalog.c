/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qbool.h"
#include "qobject/qstring.h"
#include "qobject/qnull.h"
#include "verb_catalog.h"
static bool number(const QDict *d,const char *key,int64_t lo,int64_t hi,int64_t *v){QNum *n=qobject_to(QNum,qdict_get(d,key));return n&&qnum_get_try_int(n,v)&&*v>=lo&&*v<=hi;}
static bool boolean(const QDict *d,const char *key,uint8_t *out){QBool *v=qobject_to(QBool,qdict_get(d,key));if(!v)return false;*out=qbool_get_bool(v);return true;}
static bool hashok(const char *h){if(!h||strlen(h)!=64)return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return true;}
void verb_catalog_free(VerbDeclaration *d){g_free(d);}
bool verb_catalog_parse(const QDict *d,uint8_t version,VerbDeclaration **out,Error **errp){
 ERRP_GUARD();int64_t v;VerbDeclaration *n=NULL;if(!d||!out||version<1||version>2||qdict_size(d)!=13)goto bad;
 QString *profile=qobject_to(QString,qdict_get(d,"profile")),*game=qobject_to(QString,qdict_get(d,"game"));QList *rows=qobject_to(QList,qdict_get(d,"rows")),*complement=qobject_to(QList,qdict_get(d,"complement"));
 if(!profile||strcmp(qstring_get_str(profile),"classic_view_backed_1")||!game||!rows||!complement||qlist_size(rows)!=SCUMM_VERBS||qlist_size(complement)!=SCUMM_VERBS)goto bad;
 n=g_new0(VerbDeclaration,1);n->profile.version=version;n->profile.dialect=SCUMM_DIALECT_CLASSIC;
 if(!strcmp(qstring_get_str(game),"maniac"))n->profile.game=VERB_GAME_MANIAC;else if(!strcmp(qstring_get_str(game),"other"))n->profile.game=VERB_GAME_OTHER;else goto bad;
#define NUM(dct,key,field,lo,hi) do{if(!number(dct,key,lo,hi,&v))goto bad;field=v;}while(0)
 NUM(d,"game_version",n->profile.game_version,version,version);NUM(d,"charset",n->profile.charset,0,255);NUM(d,"highlight_color",n->profile.highlight_color,0,255);NUM(d,"verb_mouse_over",n->verb_mouse_over,0,SCUMM_VERBS-1);
 if(!boolean(d,"demo",&n->profile.demo)||!boolean(d,"italian_language",&n->profile.italian_language)||!boolean(d,"italian_text_fix_enabled",&n->profile.italian_text_fix_enabled)||!boolean(d,"name_translation_known",&n->profile.name_translation_known)||!boolean(d,"name_translation_enabled",&n->profile.name_translation_enabled))goto bad;
 const QListEntry *entry;unsigned i=0;
 QLIST_FOREACH_ENTRY(rows,entry){QDict *row=qobject_to(QDict,qlist_entry_obj(entry));if(!row||qdict_size(row)!=18)goto bad;NUM(row,"slot",v,i,i);ScummVerb *b=&n->verbs[i];
  NUM(row,"id",b->id,0,65535);NUM(row,"x",b->x,0,65535);NUM(row,"y",b->y,0,65535);NUM(row,"saveid",b->saveid,0,65535);NUM(row,"imgindex",b->imgindex,0,65535);
  NUM(row,"color",b->color,0,255);NUM(row,"hicolor",b->hicolor,0,255);NUM(row,"dimcolor",b->dimcolor,0,255);NUM(row,"type",b->type,0,255);NUM(row,"charset",b->charset,0,255);NUM(row,"mode",b->mode,0,255);NUM(row,"key",b->key,0,255);NUM(row,"center",b->center,0,255);NUM(row,"prep",b->prep,0,255);NUM(row,"name_pc",b->name_pc,0,UINT32_MAX);NUM(row,"name_size",b->name_size,0,65535);
  QObject *src=qdict_get(row,"source");if(!src)goto bad;
  if(qobject_type(src)==QTYPE_QNULL){if(b->name_pc||b->name_size)goto bad;}else{QDict *source=qobject_to(QDict,src);if(!source||qdict_size(source)!=3)goto bad;ScummVerbNameSource *sp=&n->provenance.names[i];NUM(source,"view_id",sp->view_id,1,SCUMM_VIEW_ID_MAX);QNum *gen=qobject_to(QNum,qdict_get(source,"slot_generation"));uint64_t generation;if(!gen||!qnum_get_try_uint(gen,&generation))goto bad;sp->slot_generation=generation;QString *sha=qobject_to(QString,qdict_get(source,"code_sha256"));if(!sha||!hashok(qstring_get_str(sha)))goto bad;memcpy(sp->code_sha256,qstring_get_str(sha),65);sp->valid=1;}
  i++;
 }
 i=0;QLIST_FOREACH_ENTRY(complement,entry){QDict *row=qobject_to(QDict,qlist_entry_obj(entry));if(!row||qdict_size(row)!=9)goto bad;NUM(row,"slot",v,i,i);VerbComplementSlot *c=&n->complement[i];
  NUM(row,"cur_right",c->cur_right,INT16_MIN,INT16_MAX);NUM(row,"cur_bottom",c->cur_bottom,INT16_MIN,INT16_MAX);NUM(row,"old_left",c->old_left,INT16_MIN,INT16_MAX);NUM(row,"old_top",c->old_top,INT16_MIN,INT16_MAX);NUM(row,"old_right",c->old_right,INT16_MIN,INT16_MAX);NUM(row,"old_bottom",c->old_bottom,INT16_MIN,INT16_MAX);NUM(row,"orig_left",c->orig_left,INT16_MIN,INT16_MAX);NUM(row,"background_color",c->background_color,0,255);i++;
 }
#undef NUM
 *out=n;return true;
bad:g_free(n);error_setg(errp,"SCUMM_FULL: invalid verb context declaration");return false;
}
