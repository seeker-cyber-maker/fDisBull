/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_convert.h"
#include <string.h>
#include <stdio.h>
#include <inttypes.h>
/* Pinned script_v0.cpp:373-398; script_v2.cpp:368-397;
 * string.cpp:1388-1521,1734-1748. Controls 4 and 7 use distinct
 * source variable semantics; 5 and 6 require other live authorities. */
TextConvertStatus text_convert_plan(const TextConvertRequest *q,TextConvertResult *out){
 if(!q||!out||!q->charset_before)return TC_INVALID;
 if(q->variable_count>65536)return TC_INVALID;
 if(!q->plain_conversion_profile||q->text.dialect!=TEXT_CLASSIC)return TC_NEEDS_PROFILE;
 if(q->text.format!=TEXT_PARSE_STRING)return TC_INVALID;
 TextLogicToken tokens[512];TextLogicResult scan;TextLogicStatus status=text_logic_scan(&q->text,tokens,512,&scan);
 if(status!=TEXT_LOGIC_OK)return status==TEXT_LOGIC_CAPACITY?TC_CAPACITY:TC_INVALID;
 TextConvertResult r={.source=scan,.variable_generation=q->variable_generation};memcpy(r.charset,q->charset_before,512);size_t pos=0;
 for(size_t n=0;n<scan.token_count;n++){
  TextLogicToken *t=&tokens[n];
  if(t->kind==TEXT_CONTROL){
   if(t->value==4){
    if(!q->variables)return TC_NEEDS_VARIABLE;
    uint32_t index=t->argument;
    if(index>=q->variable_count)return TC_BAD_VARIABLE;
    if(q->text.version>=1&&index>=14&&index<=16){index=(uint32_t)q->variables[index];if(index>=q->variable_count)return TC_BAD_VARIABLE;}
    char decimal[16];int length=snprintf(decimal,sizeof decimal,"%" PRId32,q->variables[index]);
    if(length<0||(size_t)length>=sizeof decimal||(size_t)length>511-pos)return TC_CAPACITY;
    memcpy(r.charset+pos,decimal,(size_t)length);pos+=(size_t)length;
    if(t->append_space){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=' ';}
    continue;
   }
   if(t->value==7){
    if(!q->variables)return TC_NEEDS_VARIABLE;
    /* addStringToMessage reads consecutive raw variables: unlike control 4,
     * indices 14–16 are not passed through readVar indirection. */
    uint32_t index=t->argument;
    for(;;){
     if(index>=q->variable_count)return TC_BAD_VARIABLE;
     uint8_t c=(uint8_t)(uint32_t)q->variables[index++];
     if(!c)break;
     if(c!='@'){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=c;}
    }
    if(t->append_space){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=' ';}
    continue;
   }
   if(t->value==5||t->value==6){
    if(!q->expand_name)return t->value==5?TC_NEEDS_VERB:TC_NEEDS_NAME;
    size_t used=0;char authority[65]={0};TextConvertStatus expanded=q->expand_name(t,r.charset+pos,511-pos,&used,authority,q->expand_opaque);
    if(expanded!=TC_READY)return expanded;if(used>511-pos)return TC_INVALID;
    if(authority[0]){if(r.name_authority_used&&memcmp(r.name_authority_sha256,authority,65))return TC_STALE;
     memcpy(r.name_authority_sha256,authority,65);r.name_authority_used=true;}pos+=used;
    if(t->append_space){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=' ';}continue;
   }
   if(t->value<1||t->value>3)return TC_NEEDS_CONTROL;
   if(pos>509)return TC_CAPACITY;r.charset[pos++]=255;r.charset[pos++]=t->value;
  }else{
   if(!t->value)break;
   if(t->value!='@'){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=t->value;}
  }
  if(t->append_space){if(pos>=511)return TC_CAPACITY;r.charset[pos++]=' ';}
 }
 r.charset[pos]=0;*out=r;return TC_READY;
}
