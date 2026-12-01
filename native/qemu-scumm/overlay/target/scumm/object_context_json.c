/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "object_context_json.h"
static bool hash_ok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
char *object_context_json(const ObjectContextRuntime *r,const uint8_t *owner,const uint8_t *state,size_t n,
 ObjectContextCheckpoint cp,FullResourceDigestBytes digest,void *opaque){
 if(!r||!digest||r->version>2||r->dialect>2)return NULL;size_t size=object_context_snapshot_v3_size(r,n);
 if(!size)return NULL;g_autofree uint8_t *encoded=g_try_malloc(size);char hash[65];if(!encoded)return NULL;
 if(!object_context_snapshot_v3_encode(r,owner,state,n,digest,opaque,encoded,size)||!digest(encoded,size,hash,opaque)||!hash_ok(hash))return NULL;
 static const char *const dialects[]={"classic","nes","c64"};
 GString *j=g_string_new(NULL);g_string_append_printf(j,"{\"schema\":\"fdisbull-scumm-full-object-context-1\",\"snapshot_version\":3,\"catalog_sha256\":\"%s\",\"object_context_sha256\":\"%s\",\"version\":%u,\"dialect\":\"%s\",\"old_bundle\":%s,\"occupancy_basis\":\"authored_initial_model\",\"epoch\":%" PRIu64 ",\"control_generation\":%" PRIu64 ",\"retired\":%" PRIu64 ",\"pc\":%u,\"view_id\":%u,\"object_epoch\":%" PRIu64 ",\"mutation_generation\":%" PRIu64 ",\"global_object_count\":%d,\"local_complete\":%s,\"inventory_complete\":%s,\"inventory_count\":%u,\"inventory_ids\":[",r->catalog_sha256,hash,r->version,dialects[r->dialect],r->old_bundle?"true":"false",cp.epoch,cp.control_generation,cp.retired,cp.pc,cp.view_id,r->epoch,r->mutation_generation,r->global_object_count,r->local_complete?"true":"false",r->inventory_complete?"true":"false",r->inventory_count);
 for(uint32_t i=0;i<r->inventory_capacity;i++)g_string_append_printf(j,"%s%d",i?",":"",r->inventory_ids[i]);g_string_append(j,"],\"rows\":[");
 size_t base=107+n*2+(size_t)r->inventory_capacity*4;
 for(uint32_t i=0;i<r->row_count;i++){
  const ObjectContextEntry *e=&r->rows[i];const uint8_t *row=encoded+base+(size_t)i*245;
  const char *source=e->bytes_available?e->source_sha256:"",*span=e->bytes_available?e->span_sha256:"",*copy=e->bytes_available?(const char *)(row+178):"";
  g_string_append_printf(j,"%s{\"copy_kind\":%u,\"object_id\":%d,\"object_kind\":%u,\"slot\":%u,\"local_present\":%s,\"floating\":%s,\"bytes_available\":%s,\"source_kind\":%u,\"source_id\":%d,\"source_view_id\":%" PRIu64 ",\"source_generation\":%" PRIu64 ",\"source_offset\":%u,\"source_size\":%u,\"source_local_slot\":%u,\"source_version\":%u,\"source_dialect\":%u,\"source_old_bundle\":%u,\"source_sha256\":\"%s\",\"span_sha256\":\"%s\",\"copy_sha256\":\"%s\",\"class_bits\":%u,\"preposition_byte\":%u}",i?",":"",e->copy_kind,e->object.id,e->object.kind,e->object.local_slot,e->object.local_present?"true":"false",e->object.floating?"true":"false",e->bytes_available?"true":"false",e->source_kind,e->source_id,e->source_view_id,e->source_generation,e->source_offset,e->source_size,e->source_local_slot,e->source_version,e->source_dialect,e->source_old_bundle,source,span,copy,row[243],row[244]);
 }
 g_string_append(j,"]}");return g_string_free(j,false);
}
