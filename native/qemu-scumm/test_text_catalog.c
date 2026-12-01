/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/text_catalog.h"
#include <assert.h>
static bool real_sha(const uint8_t *p,size_t n,char out[65],void *unused){(void)unused;g_autofree char *h=g_compute_checksum_for_data(G_CHECKSUM_SHA256,p,n);if(!h)return false;memcpy(out,h,65);return true;}
int main(void){const char *json="{\"plain_conversion_profile\":true,\"enhancements_disabled\":true,\"translation_disabled\":true,\"screen_width\":320,\"charset_initial\":\"zero\",\"actor_to_print\":0,\"xpos\":1,\"ypos\":2,\"right\":319,\"center\":false,\"overhead\":true}";
 QDict *d=qobject_to(QDict,qobject_from_json(json,&error_abort));char hash[65];memset(hash,'a',64);hash[64]=0;Error *err=NULL;TextPrintContext *c=NULL;
 assert(text_catalog_admit(d,2,0,4,hash,&c,&err)&&!err&&c->current.epoch==4&&c->current.right==319&&c->current.charset[511]==0);
 uint8_t encoded[SCUMM_TEXT_SNAPSHOT_SIZE];char snapshot_hash[65];assert(text_context_snapshot_encode(c,real_sha,NULL,encoded,sizeof encoded));
 assert(real_sha(encoded,sizeof encoded,snapshot_hash,NULL)&&!strcmp(snapshot_hash,"a72dbbdc23ff894273a09c1433b0f7ad6cab84d73c7ac26c2ed97837f54729a4"));
 c->current.actor_to_print=1;c->current.has_source=true;
 c->current.source.kind=3;c->current.source.resource_kind=2;c->current.source.id=7;c->current.source.resource_id=8;c->current.source.entry_id=9;c->current.source.body_offset=4;c->current.source.body_size=32;
 memset(c->current.source.code_sha256,'a',64);c->current.source.code_sha256[64]=0;memset(c->current.source.resource_sha256,'b',64);c->current.source.resource_sha256[64]=0;
 c->current.instruction_pc=1;c->current.text_start=3;c->current.text_size=4;c->current.source_slot=2;c->current.source_slot_generation=9;
 assert(text_context_snapshot_encode(c,real_sha,NULL,encoded,sizeof encoded));
 assert(real_sha(encoded,sizeof encoded,snapshot_hash,NULL)&&!strcmp(snapshot_hash,"756849209f2a822744e6e1e4518b9a8aef4d1a7f35b5b03f605e157cfcb9bc64"));
 c->current.charset[511]=8;assert(text_context_reset(c,5)&&c->current.charset[511]==0&&c->current.generation==1);text_catalog_free(c);
 c=(void *)(uintptr_t)1;qdict_put_bool(d,"plain_conversion_profile",false);assert(!text_catalog_admit(d,2,0,4,hash,&c,&err)&&err&&c==(void *)(uintptr_t)1);error_free(err);err=NULL;
 qdict_put_bool(d,"plain_conversion_profile",true);assert(!text_catalog_admit(d,2,1,4,hash,&c,&err)&&err&&c==(void *)(uintptr_t)1);error_free(err);qobject_unref(d);puts("text catalog tests passed");}
