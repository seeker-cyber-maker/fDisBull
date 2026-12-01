/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "qobject/qdict.h"
#include "overlay/target/scumm/full_resource_catalog.h"
#include <assert.h>

static const uint8_t raw[]={4,0,0x42,0};
static bool load(const char *path,uint32_t n,uint8_t **out,void *opaque,Error **errp) {
 (void)opaque;(void)errp;if(strcmp(path,"script.bin")||n!=sizeof raw)return false;
 *out=g_memdup2(raw,sizeof raw);return true;
}
static bool verify(const uint8_t *data,uint32_t n,const char *expected,void *opaque) {
 (void)opaque;g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,data,n);
 return !strcmp(actual,expected);
}
static QDict *catalog(const char *row,const char *aliases,bool complete) {
 const char *empty="{\"count\":0,\"bounds_known\":true,\"entries_complete\":true,\"rows\":[]}";
 g_autofree char *json=g_strdup_printf("{\"resource_context\":{\"schema\":\"fdisbull-scumm-full-resources-1\","
   "\"game\":\"other\",\"tables\":{\"costume\":%s,\"room\":%s,"
   "\"script\":{\"count\":%u,\"bounds_known\":true,\"entries_complete\":%s,\"rows\":[%s]},"
   "\"sound\":%s},\"script_aliases\":[%s]}}",empty,empty,complete?2:4,complete?"true":"false",row,empty,aliases);
 QObject *obj=qobject_from_json(json,&error_abort);QDict *dict=qobject_to(QDict,obj);assert(dict);return dict;
}
int main(void) {
 g_autofree char *rawhash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,raw,sizeof raw);
 g_autofree char *bodyhash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,raw+2,2);
 g_autofree char *row=g_strdup_printf("{\"id\":1,\"backing\":\"available\",\"size\":4,"
  "\"sha256\":\"%s\",\"path\":\"script.bin\",\"initial_resident\":true,\"initial_locked\":false,"
  "\"body_offset\":2,\"body_size\":2,\"body_sha256\":\"%s\"}",rawhash,bodyhash);
 const char *alias="{\"script_id\":1,\"resource_id\":1}";
 char hash[65];memset(hash,'a',64);hash[64]=0;FullResourceAdmission *out=NULL;Error *err=NULL;
 QDict *dict=catalog(row,alias,false);
 assert(full_resource_catalog_admit(dict,2,0,hash,1,true,1,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(!err && out && out->root_alias==0 && out->row_count==1 && out->runtime.catalog.entries[0].id==1);
 assert(out->runtime.catalog.entries[0].identity.view_id>SCUMM_VIEW_ID_MAX);
 full_resource_catalog_free(out);qobject_unref(dict);
 dict=catalog(row,"",false);out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
 assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,4,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 ScummFullResource beyond={.source={.id=4,.size=2},.staged_bytes=(uint8_t *)raw+2};
 dict=catalog(row,alias,false);out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
 assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,1,raw+2,2,&beyond,1,load,verify,NULL,&out,&err));
 assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 g_autofree char *not_resident=g_strdup_printf("{\"id\":1,\"backing\":\"available\",\"size\":4,"
  "\"sha256\":\"%s\",\"path\":\"script.bin\",\"initial_resident\":false,\"initial_locked\":false,"
  "\"body_offset\":2,\"body_size\":2,\"body_sha256\":\"%s\"}",rawhash,bodyhash);
 dict=catalog(not_resident,alias,false);out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
 assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,1,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 /* No partial output on represented executable lacking alias, incomplete
  * claimed complete tables, wrong body identity, or untrusted loader path. */
 for(unsigned i=0;i<4;i++) {
  out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
  dict=catalog(row,i==0?"":alias,i==1);
  uint8_t wrong[]={0x42,1};const uint8_t *root=i==2?wrong:raw+2;
  bool ok=full_resource_catalog_admit(dict,2,0,hash,1,i!=3,1,root,2,NULL,0,load,verify,NULL,&out,&err);
  assert(!ok && out==(FullResourceAdmission *)(uintptr_t)1 && err);
  error_free(err);qobject_unref(dict);
 }
 g_autofree char *duplicate=g_strdup_printf("%s,%s",row,row);
 g_autofree char *double_alias=g_strdup_printf("%s,%s",alias,alias);
 g_autofree char *bad_body=g_strdup_printf("{\"id\":1,\"backing\":\"available\",\"size\":4,"
  "\"sha256\":\"%s\",\"path\":\"script.bin\",\"initial_resident\":false,\"initial_locked\":false,"
  "\"body_offset\":2,\"body_size\":2,\"body_sha256\":\"%s\"}",rawhash,hash);
 const char *bad_rows[]={duplicate,row,bad_body};const char *bad_aliases[]={alias,double_alias,alias};
 for(unsigned i=0;i<3;i++) {
  out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;dict=catalog(bad_rows[i],bad_aliases[i],false);
  assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,1,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
  assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 }
 g_autofree char *nul_path=g_strdup_printf("{\"id\":1,\"backing\":\"available\",\"size\":4,"
  "\"sha256\":\"%s\",\"path\":\"script\\u0000.bin\",\"initial_resident\":false,\"initial_locked\":false}",rawhash);
 dict=catalog(nul_path,"",false);out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
 assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,3,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 const char *bad_no_offset="{\"id\":0,\"backing\":\"no_offset\",\"size\":0,\"path\":\"unexpected\",\"initial_resident\":false,\"initial_locked\":false}";
 dict=catalog(bad_no_offset,"",false);out=(FullResourceAdmission *)(uintptr_t)1;err=NULL;
 assert(!full_resource_catalog_admit(dict,2,0,hash,1,true,3,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out==(FullResourceAdmission *)(uintptr_t)1 && err);error_free(err);qobject_unref(dict);
 const char *empty="{\"id\":0,\"backing\":\"no_offset\",\"size\":0,\"initial_resident\":false,\"initial_locked\":false}";
 g_autofree char *complete_rows=g_strdup_printf("%s,%s",empty,row);dict=catalog(complete_rows,alias,true);out=NULL;err=NULL;
 assert(full_resource_catalog_admit(dict,2,0,hash,1,true,1,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out->root_alias==1 && out->runtime.catalog.entries[0].backing==FULL_RESOURCE_BACKING_NO_OFFSET &&
        out->runtime.catalog.entries[0].identity.view_id==0);
 full_resource_catalog_free(out);qobject_unref(dict);
 g_autofree char *unavailable=g_strdup_printf("{\"id\":1,\"backing\":\"unavailable\",\"size\":4,"
  "\"sha256\":\"%s\",\"initial_resident\":false,\"initial_locked\":true}",rawhash);
 dict=catalog(unavailable,"",false);out=NULL;err=NULL;
 assert(full_resource_catalog_admit(dict,2,0,hash,1,true,3,raw+2,2,NULL,0,load,verify,NULL,&out,&err));
 assert(out->root_alias==-1 && out->runtime.catalog.entries[0].backing==FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE &&
        out->runtime.catalog.entries[0].locked && !out->runtime.catalog.entries[0].bytes);
 full_resource_catalog_free(out);qobject_unref(dict);
 ScummFullResource global={.source={.id=1,.size=2},.staged_bytes=(uint8_t *)raw+2};uint8_t root[]={0};
 dict=catalog(row,alias,false);out=NULL;err=NULL;
 assert(full_resource_catalog_admit(dict,2,0,hash,1,true,3,root,1,&global,1,load,verify,NULL,&out,&err));
 assert(out->root_alias==-1 && out->global_aliases[0]==0);
 full_resource_catalog_free(out);qobject_unref(dict);
 puts("full resource catalog tests passed");
}
