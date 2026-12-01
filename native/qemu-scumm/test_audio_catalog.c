/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "overlay/target/scumm/audio_catalog.h"
#include <assert.h>
static QDict *make(const char *uncertain,const char *row){GString *s=g_string_new("{\"queue_pos\":1,\"last_sound\":4294967295,\"cd_sound\":-1,\"music_timer\":-4,\"replacement_start\":9,\"external_uncertain\":");g_string_append(s,uncertain);g_string_append(s,",\"queue\":[");for(int i=0;i<10;i++){if(i)g_string_append_c(s,',');g_string_append(s,row);}g_string_append(s,"]}");QObject *o=qobject_from_json(s->str,&error_abort);g_string_free(s,true);return qobject_to(QDict,o);}
int main(void){const char *good="{\"sound\":-1,\"offset\":-2147483648,\"channel\":0,\"flags\":1,\"freq\":2,\"pan\":-3,\"volume\":4}";const char *bad="{\"sound\":true,\"offset\":0,\"channel\":0,\"flags\":0,\"freq\":0,\"pan\":0,\"volume\":0}";
 char hash[65];memset(hash,'a',64);hash[64]=0;FullResourceRuntime r={.version=1,.dialect=0,.reset_epoch=4,.initialized=true};memcpy(r.catalog_sha256,hash,65);
 for(unsigned i=0;i<5;i++){QDict *d=make(i==1?"true":"false",i==2?bad:good);Error *err=NULL;AudioCatalogContext *out=(void *)(uintptr_t)1;
 bool ok=audio_catalog_admit(d,1,ACTOR_LOGIC_CLASSIC,4,i==3?37:38,i!=4,hash,&r,&out,&err);
 if(!i){assert(ok&&!err&&out->current.queue[0].sound==-1&&out->current.queue[0].offset==INT32_MIN&&out->current.last_sound==UINT32_MAX);out->current.queue[0].sound=5;assert(out->initial.queue[0].sound==-1);audio_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(d);}
 r.version=2;
 for(unsigned count=37;count<=38;count++){QDict *d=make("false",good);Error *err=NULL;AudioCatalogContext *out=NULL;
 bool ok=audio_catalog_admit(d,2,ACTOR_LOGIC_CLASSIC,4,count,true,hash,&r,&out,&err);
 if(count==38){assert(ok&&!err);audio_catalog_free(out);}else{assert(!ok&&err&&!out);error_free(err);}qobject_unref(d);}
 puts("audio catalog tests passed");}
