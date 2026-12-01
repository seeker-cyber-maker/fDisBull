/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qbool.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qstring.h"
#include "full_resource_catalog.h"

#define MAX_BYTES (64u*1024u*1024u)
static bool num(const QDict *d,const char *key,uint64_t max,uint64_t *out,Error **e) {
 QNum *n=qobject_to(QNum,qdict_get(d,key));
 if(!n||!qnum_get_try_uint(n,out)||*out>max){error_setg(e,"SCUMM_FULL: invalid resource field %s",key);return false;}return true;
}
static bool boolean(const QDict *d,const char *key,bool *out,Error **e) {
 QBool *b=qobject_to(QBool,qdict_get(d,key));
 if(!b){error_setg(e,"SCUMM_FULL: invalid resource boolean %s",key);return false;}*out=qbool_get_bool(b);return true;
}
static const char *str(const QDict *d,const char *key,Error **e) {
 QString *s=qobject_to(QString,qdict_get(d,key));
 const char *text=s?qstring_get_str(s):NULL;
 /* QEMU represents escaped U+0000 as modified UTF-8, rejected here. */
 if(!text||!g_utf8_validate(text,-1,NULL)){error_setg(e,"SCUMM_FULL: invalid resource string %s",key);return NULL;}
 return text;
}
static bool hash_ok(const char *s) {
 if(!s||strlen(s)!=64)return false;
 for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;
 return true;
}
typedef struct VerifyCtx {
 FullCatalogVerify verify;void *opaque;const FullResourceSourceRow *rows;size_t count;
 const char *catalog_sha;unsigned version,dialect;uint64_t epoch;
} VerifyCtx;
static bool verify_row(const FullResourceManifest *m,const FullResourceSourceRow *r,void *opaque) {
 VerifyCtx *v=opaque;bool found=false;
 if(!m||!r||!v||!m->manifest_sha256||!m->expected_manifest_sha256||!m->catalog_sha256||
    strcmp(m->manifest_sha256,v->catalog_sha)||strcmp(m->expected_manifest_sha256,v->catalog_sha)||
    strcmp(m->catalog_sha256,v->catalog_sha)||m->version!=v->version||m->dialect!=v->dialect||
    m->reset_epoch!=v->epoch)return false;
 for(size_t i=0;i<v->count;i++)if(r==&v->rows[i]){found=true;break;}
 return found;
}
static bool verify_bytes(const uint8_t *p,uint32_t n,const char *hash,void *opaque) {
 VerifyCtx *v=opaque;return v->verify(p,n,hash,v->opaque);
}
void full_resource_catalog_free(FullResourceAdmission *a) {
 if(!a)return;
 if(a->owned_bytes)for(size_t i=0;i<a->row_count;i++)g_free(a->owned_bytes[i]);
 g_free(a->owned_bytes);g_free(a->rows);g_free(a->hashes);g_free(a->body_offset);g_free(a->body_size);
 g_free(a->body_hashes);g_free(a->entries);g_free(a->initial);g_free(a->global_aliases);g_free(a);
}
bool full_resource_catalog_admit(const QDict *catalog,unsigned version,unsigned dialect,
 const char *catalog_sha,uint64_t epoch,bool scheduler,uint16_t root_id,const uint8_t *root,uint32_t root_size,
 const ScummFullResource *globals,size_t ng,FullCatalogLoad load,FullCatalogVerify verify,void *opaque,
 FullResourceAdmission **out,Error **errp) {
 ERRP_GUARD();FullResourceAdmission *a=NULL;bool ok=false;size_t total_rows=0,total_bytes=0;
 static const char *const keys[]={"costume","room","script","sound"};
 static const unsigned kinds[]={FULL_RESOURCE_COSTUME,FULL_RESOURCE_ROOM,FULL_RESOURCE_SCRIPT,FULL_RESOURCE_SOUND};
 if(!catalog||version>2||dialect>2||!hash_ok(catalog_sha)||!epoch||!root||!root_size||
    (ng&&!globals)||ng>1024||!load||!verify||!out||(scheduler&&!root_id)||(!scheduler&&ng)){
  error_setg(errp,"SCUMM_FULL: invalid resource admission arguments");return false;
 }
 for(size_t i=0;i<ng;i++) {
  if(!globals[i].source.id||globals[i].source.id>65535||globals[i].source.id==root_id||
     !globals[i].staged_bytes||!globals[i].source.size){error_setg(errp,"SCUMM_FULL: invalid executable resource input");return false;}
  for(size_t j=0;j<i;j++)if(globals[j].source.id==globals[i].source.id){error_setg(errp,"SCUMM_FULL: duplicate executable resource input");return false;}
 }
 QDict *ctx=qobject_to(QDict,qdict_get(catalog,"resource_context"));
 if(!ctx){error_setg(errp,"SCUMM_FULL: resource_context must be an object");return false;}
 const char *s=str(ctx,"schema",errp);if(!s||strcmp(s,"fdisbull-scumm-full-resources-1")){
  if(s)error_setg(errp,"SCUMM_FULL: unsupported resource context schema");return false;}
 s=str(ctx,"game",errp);if(!s)return false;
 if(strcmp(s,"maniac")&&strcmp(s,"other")){error_setg(errp,"SCUMM_FULL: unsupported resource game");return false;}
 bool maniac=!strcmp(s,"maniac");
 QDict *tables=qobject_to(QDict,qdict_get(ctx,"tables"));
 QList *aliases=qobject_to(QList,qdict_get(ctx,"script_aliases"));
 if(!tables||!aliases||qlist_size(aliases)>1024||(!scheduler&&qlist_size(aliases))){error_setg(errp,"SCUMM_FULL: invalid resource tables or aliases");return false;}
 FullResourceManifest manifest={.version=version,.dialect=dialect,.manifest_sha256=catalog_sha,
  .expected_manifest_sha256=catalog_sha,.catalog_sha256=catalog_sha,.reset_epoch=epoch};
 for(unsigned t=0;t<4;t++) {
  QDict *table=qobject_to(QDict,qdict_get(tables,keys[t]));uint64_t count;bool bounds,complete;
  QList *rows=table?qobject_to(QList,qdict_get(table,"rows")):NULL;
  if(!table||!rows){error_setg(errp,"SCUMM_FULL: invalid resource table %s",keys[t]);return false;}
  if(!num(table,"count",65536,&count,errp)||!boolean(table,"bounds_known",&bounds,errp)||
     !boolean(table,"entries_complete",&complete,errp))return false;
  if((complete&&!bounds)||(!bounds&&count!=0)||qlist_size(rows)>1024-total_rows){error_setg(errp,"SCUMM_FULL: invalid resource table bounds");return false;}
  manifest.resource_count[kinds[t]]=count;manifest.bounds_known[kinds[t]]=bounds;manifest.entries_complete[kinds[t]]=complete;
  total_rows+=qlist_size(rows);
 }
 if(scheduler && manifest.bounds_known[FULL_RESOURCE_SCRIPT]) {
  uint32_t count=manifest.resource_count[FULL_RESOURCE_SCRIPT];
  if(root_id>=count){error_setg(errp,"SCUMM_FULL: root script outside resource table");return false;}
  for(size_t i=0;i<ng;i++)if(globals[i].source.id>=count){
   error_setg(errp,"SCUMM_FULL: global script outside resource table");return false;
  }
 }
 a=g_new0(FullResourceAdmission,1);a->root_alias=-1;a->row_count=total_rows;a->global_count=ng;a->game_is_maniac=maniac;
 a->rows=g_new0(FullResourceSourceRow,MAX(total_rows,1));a->owned_bytes=g_new0(uint8_t *,MAX(total_rows,1));
 a->hashes=g_malloc0_n(MAX(total_rows,1),sizeof *a->hashes);a->body_offset=g_new0(uint32_t,MAX(total_rows,1));
 a->body_size=g_new0(uint32_t,MAX(total_rows,1));a->body_hashes=g_malloc0_n(MAX(total_rows,1),sizeof *a->body_hashes);
 a->entries=g_new0(FullResourceEntry,MAX(total_rows,1));a->initial=g_new0(FullResourceEntry,MAX(total_rows,1));
 a->global_aliases=g_new(int32_t,MAX(ng,1));for(size_t i=0;i<ng;i++)a->global_aliases[i]=-1;
 size_t pos=0;
 for(unsigned t=0;t<4;t++) {
  QDict *table=qobject_to(QDict,qdict_get(tables,keys[t]));QList *rows=qobject_to(QList,qdict_get(table,"rows"));
  const QListEntry *entry;QLIST_FOREACH_ENTRY(rows,entry) {
   QDict *row=qobject_to(QDict,qlist_entry_obj(entry));uint64_t id,size;bool resident,locked;
   if(!row){error_setg(errp,"SCUMM_FULL: resource row must be an object");goto done;}
   if(!num(row,"id",65535,&id,errp)||!num(row,"size",MAX_BYTES,&size,errp)||
      !boolean(row,"initial_resident",&resident,errp)||!boolean(row,"initial_locked",&locked,errp))goto done;
   if(manifest.bounds_known[kinds[t]]&&id>=manifest.resource_count[kinds[t]]){error_setg(errp,"SCUMM_FULL: resource ID outside table");goto done;}
   for(size_t j=0;j<pos;j++)if(a->rows[j].scumm_type==t&&a->rows[j].id==id){error_setg(errp,"SCUMM_FULL: duplicate resource ID");goto done;}
   const char *backing=str(row,"backing",errp);if(!backing)goto done;
   unsigned b=!strcmp(backing,"available")?FULL_RESOURCE_BACKING_AVAILABLE:!strcmp(backing,"no_offset")?FULL_RESOURCE_BACKING_NO_OFFSET:
              !strcmp(backing,"unavailable")?FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE:UINT_MAX;
   if(b==UINT_MAX){error_setg(errp,"SCUMM_FULL: invalid resource backing");goto done;}
   if(b==FULL_RESOURCE_BACKING_NO_OFFSET) {
    if(size||qdict_haskey(row,"sha256")||qdict_haskey(row,"path")){error_setg(errp,"SCUMM_FULL: invalid no-offset resource");goto done;}
   } else {
    const char *hash=str(row,"sha256",errp);if(!hash)goto done;
    if(!size||!hash_ok(hash)){error_setg(errp,"SCUMM_FULL: invalid resource digest or size");goto done;}
    g_strlcpy(a->hashes[pos],hash,65);
    if(b==FULL_RESOURCE_BACKING_AVAILABLE) {
     const char *path=str(row,"path",errp);if(!path)goto done;
     if(!*path||*path=='/'||size>MAX_BYTES-total_bytes){error_setg(errp,"SCUMM_FULL: invalid resource path or total size");goto done;}
     if(!load(path,size,&a->owned_bytes[pos],opaque,errp)||!a->owned_bytes[pos]) {
      if(!*errp)error_setg(errp,"SCUMM_FULL: resource loader failed");goto done;
     }
     if(!verify(a->owned_bytes[pos],size,hash,opaque)){error_setg(errp,"SCUMM_FULL: resource digest mismatch");goto done;}
     total_bytes+=size;
    } else if(qdict_haskey(row,"path")){error_setg(errp,"SCUMM_FULL: unavailable resource cannot have path");goto done;}
   }
   bool has_body=qdict_haskey(row,"body_offset")||qdict_haskey(row,"body_size")||qdict_haskey(row,"body_sha256");
   if(has_body) {
    uint64_t offset,length;const char *hash;
    if(b!=FULL_RESOURCE_BACKING_AVAILABLE){error_setg(errp,"SCUMM_FULL: body requires available resource");goto done;}
    if(!num(row,"body_offset",size,&offset,errp)||
       !num(row,"body_size",size,&length,errp))goto done;
    hash=str(row,"body_sha256",errp);if(!hash)goto done;
    if(!length||offset>size||length>size-offset||!hash_ok(hash)||
       !verify(a->owned_bytes[pos]+offset,length,hash,opaque)){error_setg(errp,"SCUMM_FULL: invalid resource body");goto done;}
    a->body_offset[pos]=offset;a->body_size[pos]=length;g_strlcpy(a->body_hashes[pos],hash,65);
   }
   a->rows[pos]=(FullResourceSourceRow){.scumm_type=t,.id=id,.size=size,.version=version,.dialect=dialect,
    .bytes=a->owned_bytes[pos],.view_id=b==FULL_RESOURCE_BACKING_AVAILABLE?SCUMM_VIEW_ID_MAX+1u+pos:0,
    .view_generation=b==FULL_RESOURCE_BACKING_AVAILABLE?1:0,.sha256=a->hashes[pos],.backing=b,
    .initial_resident=resident,.initial_locked=locked};pos++;
  }
 }
 const QListEntry *entry;QLIST_FOREACH_ENTRY(aliases,entry) {
  QDict *alias=qobject_to(QDict,qlist_entry_obj(entry));uint64_t id,resource;
  if(!alias){error_setg(errp,"SCUMM_FULL: invalid script alias");goto done;}
  if(!num(alias,"script_id",65535,&id,errp)||!num(alias,"resource_id",65535,&resource,errp))goto done;
  if(!id||id!=resource){error_setg(errp,"SCUMM_FULL: inconsistent script alias");goto done;}
  int32_t row_index=-1;for(size_t i=0;i<pos;i++)if(a->rows[i].scumm_type==FULL_RESOURCE_SCUMM_SCRIPT&&a->rows[i].id==id)row_index=i;
  if(row_index<0||a->rows[row_index].backing!=FULL_RESOURCE_BACKING_AVAILABLE||!a->body_size[row_index]){error_setg(errp,"SCUMM_FULL: alias resource unavailable");goto done;}
  const uint8_t *code=NULL;uint32_t code_size=0;int32_t *slot=NULL;
  if(id==root_id){code=root;code_size=root_size;slot=&a->root_alias;}
  else for(size_t j=0;j<ng;j++)if(globals[j].source.id==id){code=globals[j].staged_bytes;code_size=globals[j].source.size;slot=&a->global_aliases[j];break;}
  if(!slot||*slot!=-1||!code||code_size!=a->body_size[row_index]||memcmp(code,a->owned_bytes[row_index]+a->body_offset[row_index],code_size)){
   error_setg(errp,"SCUMM_FULL: executable alias mismatch");goto done;}
  if(id==root_id&&!a->rows[row_index].initial_resident){error_setg(errp,"SCUMM_FULL: root script alias must initially be resident");goto done;}
  *slot=row_index;
 }
 if(scheduler) {
  for(size_t i=0;i<pos;i++)if(a->rows[i].scumm_type==FULL_RESOURCE_SCUMM_SCRIPT) {
   uint32_t id=a->rows[i].id;bool represented=id==root_id;
   for(size_t j=0;j<ng;j++)if(globals[j].source.id==id)represented=true;
   if(represented){bool found=a->root_alias==(int32_t)i;for(size_t j=0;j<ng;j++)if(a->global_aliases[j]==(int32_t)i)found=true;
    if(!found){error_setg(errp,"SCUMM_FULL: represented executable lacks alias");goto done;}}
  }
 }
 VerifyCtx verify_ctx={.verify=verify,.opaque=opaque,.rows=a->rows,.count=pos,.catalog_sha=catalog_sha,
                       .version=version,.dialect=dialect,.epoch=epoch};
 enum FullResourceStatus status=full_resource_runtime_init(&a->runtime,&manifest,
  a->rows,pos,a->entries,MAX(pos,1),a->initial,MAX(pos,1),verify_bytes,verify_row,&verify_ctx);
 if(status!=FULL_RESOURCE_OK){error_setg(errp,"SCUMM_FULL: resource table validation failed (%d)",status);goto done;}
 *out=a;a=NULL;ok=true;
done:
 full_resource_catalog_free(a);return ok;
}
