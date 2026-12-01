/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "audio_catalog.h"
static bool hash_ok(const char *h){if(!h||h[64])return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return true;}
static bool num(const QDict *d,const char *key,int64_t min,int64_t max,int64_t *out,Error **errp){
 QNum *n=qobject_to(QNum,qdict_get(d,key));if(!n||!qnum_get_try_int(n,out)||*out<min||*out>max){error_setg(errp,"SCUMM_FULL: invalid audio field %s",key);return false;}return true;
}
void audio_catalog_free(AudioCatalogContext *c){g_free(c);}
bool audio_catalog_admit(const QDict *ctx,unsigned version,ActorLogicDialect dialect,uint64_t epoch,size_t variables,
 bool hooks_disabled,const char hash[65],const FullResourceRuntime *resources,AudioCatalogContext **out,Error **errp){
 ERRP_GUARD();if(!ctx||!out||version>2||dialect>ACTOR_LOGIC_C64||!hooks_disabled||!hash_ok(hash)||!resources||
  !resources->initialized||resources->version!=version||resources->dialect!=(unsigned)dialect||resources->reset_epoch!=epoch||
  memcmp(resources->catalog_sha256,hash,65)||(version>0&&variables<38)){
  error_setg(errp,"SCUMM_FULL: invalid audio catalog binding");return false;}
 AudioCatalogContext *s=g_new0(AudioCatalogContext,1);s->current.version=version;s->current.dialect=dialect;s->current.reset_epoch=epoch;int64_t v;
#define N(key,lo,hi,target) do{if(!num(ctx,key,lo,hi,&v,errp))goto bad;target=v;}while(0)
 N("queue_pos",0,10,s->current.queue_pos);N("last_sound",0,UINT32_MAX,s->current.last_sound);
 N("cd_sound",INT16_MIN,INT16_MAX,s->current.cd_sound);N("music_timer",INT32_MIN,INT32_MAX,s->current.music_timer);
 N("replacement_start",0,UINT32_MAX,s->current.replacement_start);
 QBool *uncertain=qobject_to(QBool,qdict_get(ctx,"external_uncertain"));if(!uncertain||qbool_get_bool(uncertain)){error_setg(errp,"SCUMM_FULL: audio external state must be certain at admission");goto bad;}
 QList *queue=qobject_to(QList,qdict_get(ctx,"queue"));if(!queue||qlist_size(queue)!=10){error_setg(errp,"SCUMM_FULL: invalid audio queue");goto bad;}
 const QListEntry *e;unsigned i=0;QLIST_FOREACH_ENTRY(queue,e){QDict *row=qobject_to(QDict,qlist_entry_obj(e));if(!row){error_setg(errp,"SCUMM_FULL: invalid audio queue row");goto bad;}
#define R(key,lo,hi,target) do{if(!num(row,key,lo,hi,&v,errp))goto bad;target=v;}while(0)
 R("sound",INT16_MIN,INT16_MAX,s->current.queue[i].sound);R("offset",INT32_MIN,INT32_MAX,s->current.queue[i].offset);
 R("channel",INT16_MIN,INT16_MAX,s->current.queue[i].channel);R("flags",INT16_MIN,INT16_MAX,s->current.queue[i].flags);
 R("freq",INT16_MIN,INT16_MAX,s->current.queue[i].freq);R("pan",INT16_MIN,INT16_MAX,s->current.queue[i].pan);R("volume",INT16_MIN,INT16_MAX,s->current.queue[i].volume);i++;
#undef R
 }
#undef N
 memcpy(s->catalog_sha256,hash,65);s->initial=s->current;*out=s;return true;
bad:audio_catalog_free(s);return false;
}
