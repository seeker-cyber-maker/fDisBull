/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_expand.h"
#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#include <inttypes.h>
/* string.cpp:1605-1618,1678-1694,1734-1748; object.cpp:1251-1280,
 * 1600-1619; script_v2.cpp:450-455, pinned 38af1883. */
static bool hashok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
/* The borrowed view was matched to the admitted immutable source by the
 * caller. Scan its exact resource-string span using the canonical scanner. */
static TextExpandStatus append_resource(TextExpandResult *r,const TextExpandRequest *q,
    const TextExpandView *view,uint32_t view_id,const char code_sha[65],uint32_t start,uint32_t size){
 if(!size || start>=view->size || size>view->size-start)return TE_STALE;
 TextLogicToken *tokens=malloc((size_t)size*sizeof(*tokens));if(!tokens)return TE_CAPACITY;
 TextLogicSource source={.kind=3,.resource_kind=(uint8_t)view->resource_kind,.id=view_id,
  .resource_id=view->resource_id,.body_offset=view->body_offset,.body_size=(uint32_t)view->size};
 memcpy(source.code_sha256,code_sha,65);memcpy(source.resource_sha256,view->resource_sha256,65);
 TextLogicRequest scan={.source=source,.version=q->version,.dialect=TEXT_CLASSIC,
  .format=TEXT_RESOURCE_STRING,.bytes=view->bytes,.size=view->size,.start=start,.instruction_pc=start};
 TextLogicResult parsed;TextLogicStatus status=text_logic_scan(&scan,tokens,size,&parsed);
 if(status!=TEXT_LOGIC_OK || parsed.encoded_size!=size){free(tokens);return TE_STALE;}
 for(size_t i=0;i<parsed.token_count;i++){
  const TextLogicToken *t=&tokens[i];
  if(t->kind==TEXT_CONTROL){
   if(t->value==4 || t->value==7){
    uint32_t index=(uint32_t)t->argument|((uint32_t)t->argument2<<8);
    if(index>=q->variable_count){free(tokens);return TE_BAD_VARIABLE;}
    if(t->value==4){
     if(index>=14&&index<=16){int32_t indirect=q->variables[index];if(indirect<0||(uint32_t)indirect>=q->variable_count){free(tokens);return TE_BAD_VARIABLE;}index=(uint32_t)indirect;}
     char decimal[16];int n=snprintf(decimal,sizeof decimal,"%" PRId32,q->variables[index]);
     if(n<0||(size_t)n>=sizeof decimal||(size_t)n>sizeof r->bytes-r->size){free(tokens);return TE_CAPACITY;}
     memcpy(r->bytes+r->size,decimal,(size_t)n);r->size+=(size_t)n;
    }else{
     for(;;){if(index>=q->variable_count){free(tokens);return TE_BAD_VARIABLE;}uint8_t c=(uint8_t)(uint32_t)q->variables[index++];if(!c)break;
      if(c!='@'){if(r->size==sizeof r->bytes){free(tokens);return TE_CAPACITY;}r->bytes[r->size++]=c;}}
    }
    continue;
   }
   if(t->value!=1&&t->value!=2&&t->value!=3&&t->value!=8){free(tokens);return TE_NEEDS_NESTED_CONTROL;}
   if(sizeof r->bytes-r->size<2){free(tokens);return TE_CAPACITY;}
   r->bytes[r->size++]=255;r->bytes[r->size++]=t->value;
  }else if(t->value!='@'){
   if(r->size==sizeof r->bytes){free(tokens);return TE_CAPACITY;}r->bytes[r->size++]=t->value;
  }
 }
 free(tokens);return TE_READY;
}
TextExpandStatus text_expand(const TextExpandRequest *q,TextExpandVerify verify,TextExpandVerbView verb_view,TextExpandActorView actor_view,void *opaque,TextExpandResult *out){
 if(!q||!out||!verify||!q->variables||!q->variable_count||q->variable_count>65536||q->version>2||q->dialect!=SCUMM_DIALECT_CLASSIC||q->control<5||q->control>7)return TE_INVALID;
 if(q->version==0)return TE_INVALID; /* v0 parse-string emits literals, never control tokens. */
 if(q->source.kind!=3||!q->source.source_id||q->source.source_id>=((uint32_t)1<<29)||!hashok(q->source.code_sha256)||!hashok(q->source.catalog_sha256)||q->insn.fault||q->insn.pc!=q->source.pc||q->insn.next<=q->insn.pc||q->token.kind!=TEXT_CONTROL||q->token.value!=q->control||q->token.argument_count!=1||q->token.argument!=q->variable_index||q->token.size!=2||q->token.offset<q->insn.payload_pc||q->token.offset>=q->insn.next||q->insn.next-q->token.offset<2||!verify(q,opaque))return TE_STALE;TextExpandResult r={.variable_generation=q->variable_generation};uint32_t index=q->variable_index;if(index>=q->variable_count)return TE_BAD_VARIABLE;
 if(q->control==7){for(;;){if(index>=q->variable_count)return TE_BAD_VARIABLE;uint8_t c=(uint8_t)(uint32_t)q->variables[index++];if(!c)break;if(c!='@'){if(r.size==sizeof r.bytes)return TE_CAPACITY;r.bytes[r.size++]=c;}}r.resolved=q->variable_index;*out=r;return TE_READY;}
 if(q->version>=1&&index>=14&&index<=16){index=(uint32_t)q->variables[index];if(index>=q->variable_count)return TE_BAD_VARIABLE;}
 int32_t value=q->variables[index];r.resolved=value;if(!value){*out=r;return TE_READY;}
 if(q->control==5){
  if(!q->runtime||(!q->runtime->enabled&&!q->full_verb_authority)||!q->verb_names)return TE_NEEDS_VERB_TABLE;if(q->verb_generation!=q->runtime->ui_revision)return TE_STALE;
  unsigned k;for(k=1;k<SCUMM_VERBS;k++){const ScummVerb *v=&q->runtime->verbs[k];if((int32_t)v->id==value&&!v->type&&!v->saveid)break;}if(k==SCUMM_VERBS){*out=r;return TE_READY;}
  const ScummVerb *v=&q->runtime->verbs[k];const ScummVerbNameSource *src=&q->verb_names->names[k];if(!src->valid){if(q->full_verb_authority && !v->name_pc && !v->name_size){*out=r;return TE_READY;}return TE_NEEDS_VERB_RESOURCE;}if(!src->view_id||!hashok(src->code_sha256)||!verb_view)return TE_STALE;
  TextExpandView view;if(!verb_view(src,&view,opaque)||!view.bytes||view.size>65536||!hashok(view.resource_sha256)||v->name_pc>=view.size||v->name_size>=view.size-v->name_pc||view.bytes[v->name_pc+v->name_size]!=0)return TE_STALE;
  TextExpandStatus st=append_resource(&r,q,&view,src->view_id,src->code_sha256,v->name_pc,(uint32_t)v->name_size+1);if(st!=TE_READY)return st;r.selected_slot=k;r.source_view_id=src->view_id;r.source_start=v->name_pc;r.source_size=(uint32_t)v->name_size+1;r.source_resource_kind=view.resource_kind;r.source_resource_id=view.resource_id;r.source_body_offset=view.body_offset;r.source_body_size=(uint32_t)view.size;memcpy(r.source_code_sha256,src->code_sha256,65);memcpy(r.source_resource_sha256,view.resource_sha256,65);*out=r;return TE_READY;
 }
 if(!q->actor_count||q->actor_count>256)return TE_NEEDS_ACTOR_CONTEXT;
 /* v0 built-in actor-name table is not the mutable ActorNameEntry store. */
 bool actor=q->version==0?(((uint32_t)value>>8)&255)==2:value<(int64_t)q->actor_count;
 if(!actor)return TE_NEEDS_OBJECT_OVERRIDES;
 int32_t id=q->version==0?(int32_t)((uint32_t)value&255):value;if(id<0||(size_t)id>=q->actor_count)return TE_BAD_ACTOR;
 if(q->version==0){if(!id){*out=r;return TE_READY;}return TE_NEEDS_V0_BUILTIN_NAME;}
 if(!q->actor_names)return TE_NEEDS_ACTOR_NAMES;if(!hashok(q->actor_names_sha256))return TE_STALE;
 const ActorNameEntry *name=&q->actor_names[id];if(!name->present){*out=r;return TE_READY;}
 if(!name->source.view_id||!hashok(name->source.code_sha256)||!hashok(name->source.resource_sha256)||!actor_view)return TE_STALE;
 TextExpandView view;if(!actor_view(&name->source,&view,opaque)||!view.bytes||view.size!=name->source.body_size||view.size>65536||view.resource_kind!=name->source.resource_kind||view.resource_id!=name->source.resource_id||view.body_offset!=name->source.body_offset||memcmp(view.resource_sha256,name->source.resource_sha256,65)||!name->size||name->start>=view.size||name->size>view.size-name->start||view.bytes[name->start+name->size-1]!=0)return TE_STALE;
 TextExpandStatus st=append_resource(&r,q,&view,name->source.view_id,name->source.code_sha256,name->start,name->size);if(st!=TE_READY)return st;r.source_view_id=name->source.view_id;r.source_start=name->start;r.source_size=name->size;r.source_resource_kind=view.resource_kind;r.source_resource_id=view.resource_id;r.source_body_offset=view.body_offset;r.source_body_size=(uint32_t)view.size;memcpy(r.source_code_sha256,name->source.code_sha256,65);memcpy(r.source_resource_sha256,view.resource_sha256,65);*out=r;return TE_READY;
}
