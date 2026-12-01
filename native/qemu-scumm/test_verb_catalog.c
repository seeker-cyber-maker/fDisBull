/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qobject/qjson.h"
#include "verb_catalog.h"
#include <assert.h>
static QDict *make(unsigned bad){
 GString *s=g_string_new("{\"profile\":\"classic_view_backed_1\",\"game\":\"maniac\",\"game_version\":2,\"demo\":false,\"charset\":1,\"highlight_color\":14,\"italian_language\":false,\"italian_text_fix_enabled\":false,\"name_translation_known\":true,\"name_translation_enabled\":false,\"verb_mouse_over\":0,\"rows\":[");
 for(unsigned i=0;i<100;i++){
  const char *source="null";bool owned=false;char digest[65];memset(digest,bad==6?'G':'b',64);digest[64]=0;
  if((bad==4||bad==6)&&i==1){owned=true;source=g_strdup_printf("{\"view_id\":2,\"slot_generation\":3,\"code_sha256\":\"%s\"}",digest);}
  g_string_append_printf(s,"%s{\"slot\":%u,\"id\":%s,\"x\":0,\"y\":0,\"saveid\":0,\"imgindex\":0,\"color\":2,\"hicolor\":0,\"dimcolor\":0,\"type\":0,\"charset\":1,\"mode\":0,\"key\":0,\"center\":0,\"prep\":0,\"name_pc\":0,\"name_size\":%u,\"source\":%s}",i?",":"",bad==2&&i==2?3:i,bad==1&&i==1?"true":"0",(bad==4||bad==5||bad==6)&&i==1?1:0,source);
  if(owned)g_free((void *)source);
 }
 g_string_append(s,"],\"complement\":[");for(unsigned i=0;i<100;i++)g_string_append_printf(s,"%s{\"slot\":%u,\"cur_right\":0,\"cur_bottom\":0,\"old_left\":%d,\"old_top\":0,\"old_right\":0,\"old_bottom\":0,\"orig_left\":0,\"background_color\":0}",i?",":"",i,bad==3&&i==1?32768:-1);g_string_append(s,"]}");QObject *o=qobject_from_json(s->str,&error_abort);g_string_free(s,true);return qobject_to(QDict,o);
}
int main(void){for(unsigned i=0;i<7;i++){QDict *d=make(i);VerbDeclaration *out=(void *)(uintptr_t)1;Error *err=NULL;bool ok=verb_catalog_parse(d,2,&out,&err);if(!i||i==4){assert(ok&&!err&&out->profile.version==2&&out->complement[1].old_left==-1&&out->verbs[1].color==2&&out->provenance.names[1].valid==(i==4));verb_catalog_free(out);}else{assert(!ok&&err&&out==(void *)(uintptr_t)1);error_free(err);}qobject_unref(d);}return 0;}
