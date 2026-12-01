/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_name_callsite.h"
#include "text_expand.h"
#include <stdlib.h>
#include <string.h>
static bool token_equal(const TextLogicToken *a,const TextLogicToken *b){
 return a->kind==b->kind&&a->offset==b->offset&&a->size==b->size&&a->value==b->value&&
  a->argument==b->argument&&a->argument2==b->argument2&&a->argument_count==b->argument_count&&a->append_space==b->append_space;
}
static bool verify(const TextExpandRequest *r,void *opaque){
 const TextNameCpuContext *c=opaque;if(!c||!c->cpu||!c->callsite.full||!c->callsite.full->text_context||!c->request||
  c->registry!=c->callsite.full->live_view_registry||c->digest!=c->callsite.full->live_text_digest||c->digest_opaque||
  c->request->expand_name!=text_cpu_expand_name||c->request->expand_opaque!=c||
  c->cpu->pc!=c->callsite.pc||r->variable_generation!=c->cpu->retired||
  r->variables!=c->callsite.full->vars||r->variable_count!=c->callsite.full->variable_count||
  r->actor_names!=c->callsite.full->actor_names||r->actor_count!=c->callsite.full->actor.state.actor_count||
  !text_cpu_validate_base(c->request,(void *)&c->callsite))return false;
 TextLogicRequest scan={.source=c->request->source,.version=c->request->version,.dialect=TEXT_CLASSIC,
  .format=TEXT_PARSE_STRING,.bytes=c->request->code,.size=c->request->code_size,
  .start=c->request->insn.payload_pc,.instruction_pc=c->request->insn.pc};
 TextLogicToken tokens[512];TextLogicResult result;
 if(text_logic_scan(&scan,tokens,512,&result)!=TEXT_LOGIC_OK||result.next_pc!=c->request->insn.next)return false;
 for(size_t i=0;i<result.token_count;i++)if(token_equal(&tokens[i],&r->token))return true;
 return false;
}
static bool verb_view(const ScummVerbNameSource *s,TextExpandView *out,void *opaque){
 const TextNameCpuContext *c=opaque;if(!s||!out||!c||!c->registry||!c->request)return false;
 const ScummCodeView *v=scumm_view_get(c->registry,s->view_id);
 if(!v||!v->resource||!v->resource->bytes||v->resource->version!=c->request->version||v->resource->dialect!=c->request->dialect||v->body_offset>v->resource->size||v->body_size>v->resource->size-v->body_offset||memcmp(v->body_sha256,s->code_sha256,65))return false;
 char resource_hash[65],body_hash[65];if(!c->digest(v->resource->bytes,v->resource->size,resource_hash,NULL)||memcmp(resource_hash,v->resource->sha256,65)||!c->digest(v->resource->bytes+v->body_offset,v->body_size,body_hash,NULL)||memcmp(body_hash,v->body_sha256,65))return false;
 *out=(TextExpandView){.bytes=v->resource->bytes+v->body_offset,.size=v->body_size,.resource_kind=v->resource->kind,.resource_id=v->resource->id,.body_offset=v->body_offset};memcpy(out->resource_sha256,v->resource->sha256,65);return true;
}
static bool actor_view(const ActorNameSource *s,TextExpandView *out,void *opaque){
 const TextNameCpuContext *c=opaque;if(!s||!out||!c||!c->registry)return false;
 const ScummCodeView *v=scumm_view_get(c->registry,s->view_id);
 if(!v||!v->resource||!v->resource->bytes||v->resource->version!=c->request->version||
  v->resource->dialect!=c->request->dialect||v->body_offset>v->resource->size||
  v->body_size>v->resource->size-v->body_offset||v->resource->kind!=s->resource_kind||
  v->resource->id!=s->resource_id||v->body_offset!=s->body_offset||v->body_size!=s->body_size||
  memcmp(v->body_sha256,s->code_sha256,65)||memcmp(v->resource->sha256,s->resource_sha256,65))return false;
 *out=(TextExpandView){.bytes=v->resource->bytes+v->body_offset,.size=v->body_size,
  .resource_kind=v->resource->kind,.resource_id=v->resource->id,.body_offset=v->body_offset};
 memcpy(out->resource_sha256,v->resource->sha256,65);return true;
}
TextConvertStatus text_cpu_expand_name(const TextLogicToken *token,uint8_t *out,size_t capacity,size_t *used,char authority[65],void *opaque){
 const TextNameCpuContext *c=opaque;if(!token||!out||!used||!authority||!c||!c->cpu||!c->request||!c->callsite.full||!c->callsite.full->text_context||!c->digest)return TC_STALE;
 ScummFullState *f=c->callsite.full;TextExpandRequest r={.version=c->request->version,.dialect=c->request->dialect,
  .control=token->value,.variable_index=token->argument,.insn=c->request->insn,.token=*token,
  .variable_generation=c->cpu->retired,.variables=f->vars,.variable_count=f->variable_count,
  .actor_names=f->actor_names,.actor_count=f->actor_enabled?f->actor.state.actor_count:0,
  .runtime=f->verb_authority?f->live_runtime:NULL,.verb_names=f->verb_provenance,.verb_generation=f->live_runtime?f->live_runtime->ui_revision:0,.full_verb_authority=f->verb_authority!=NULL};
 r.source=(ActorLogicSource){.kind=3,.source_id=f->view_id,.pc=c->callsite.pc,
  .slot=f->active_slot,.slot_generation=f->active_generation};
 memcpy(r.source.code_sha256,f->active_text_source.code_sha256,65);memcpy(r.source.catalog_sha256,f->text_context->catalog_sha256,65);
 if(r.actor_count>256)return TC_STALE;
 if(r.actor_names&&r.actor_count){size_t size=actor_name_snapshot_size(r.actor_count);uint8_t *bytes=malloc(size);if(!bytes)return TC_CAPACITY;
  bool ok=actor_name_snapshot_encode(r.actor_names,r.actor_count,bytes,size)&&c->digest(bytes,size,r.actor_names_sha256,c->digest_opaque);free(bytes);if(!ok)return TC_STALE;}
 char verb_hash[65]={0};if(f->verb_authority){uint8_t bytes[VERB_AUTHORITY_SNAPSHOT_SIZE];if(f->verb_authority->runtime!=f->live_runtime||f->verb_authority->views!=c->registry||f->verb_authority->provenance!=f->verb_provenance||!verb_authority_snapshot(f->verb_authority,bytes,sizeof bytes)||!c->digest(bytes,sizeof bytes,verb_hash,NULL))return TC_STALE;}
 TextExpandResult expanded;TextExpandStatus status=text_expand(&r,verify,verb_view,actor_view,opaque,&expanded);
 if(status==TE_READY){if(expanded.size>capacity)return TC_CAPACITY;memcpy(out,expanded.bytes,expanded.size);*used=expanded.size;if(f->verb_authority && r.actor_names_sha256[0]){char combined[130];memcpy(combined,verb_hash,65);memcpy(combined+65,r.actor_names_sha256,65);if(!c->digest((const uint8_t *)combined,sizeof combined,authority,NULL))return TC_STALE;}
  else memcpy(authority,token->value==5?verb_hash:r.actor_names_sha256,65);return TC_READY;}
 if(status==TE_BAD_VARIABLE)return TC_BAD_VARIABLE;if(status==TE_BAD_ACTOR)return TC_BAD_ACTOR;
 if(status==TE_CAPACITY)return TC_CAPACITY;if(status==TE_NEEDS_NESTED_CONTROL)return TC_NEEDS_CONTROL;
 if(status==TE_STALE||status==TE_INVALID)return TC_STALE;
 return TC_NEEDS_NAME;
}
