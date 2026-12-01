/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "v0_bitvars_catalog.h"
#include <assert.h>
static QDict *make(unsigned bad){
 GString *s=g_string_new(NULL);g_string_append_printf(s,"{\"profile\":%s,\"initial\":[",bad==14?"\"classic_int32_shift_1\\u0000evil\"":bad==1?"\"other\"":bad==2?"true":"\"classic_int32_shift_1\"");
 unsigned count=bad==3?511:bad==4?513:512;
 for(unsigned i=0;i<count;i++){const char *item=bad==5&&i==71?"true":bad==6&&i==71?"1.0":bad==7&&i==71?"-1":bad==8&&i==71?"256":bad==9&&i==71?"null":bad==10&&i==71?"\"1\"":i==511?"255":"0";g_string_append_printf(s,"%s%s",i?",":"",item);}
 g_string_append(s,bad==11?"],\"extra\":0}":"]}");QObject *o=qobject_from_json(s->str,&error_abort);g_string_free(s,true);return qobject_to(QDict,o);
}
int main(void){for(unsigned i=0;i<=14;i++){QDict *d=make(i);V0BitsDeclaration *out=(void *)(uintptr_t)1;Error *err=NULL;bool ok=v0_bits_catalog_parse(d,i==12?1:0,i==13?1:0,&out,&err);if(i==0){assert(ok&&!err&&out&&out->initial[0]==0&&out->initial[511]==255);v0_bits_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(d);}return 0;}
