/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_authority.h"
#include "text_logic.h"
#include <stdlib.h>
#include <string.h>
static bool hashok(const char *h){if(!h||h[64])return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return true;}
static bool seedok(const ScummViewRegistry *registry,unsigned version,const ScummVerb *verbs,const ScummVerbProvenance *p,VerbAuthorityDigest digest,void *opaque){
 if(!registry||!verbs||!p||!digest)return false;
 for(unsigned i=0;i<SCUMM_VERBS;i++){
  const ScummVerb *v=&verbs[i];const ScummVerbNameSource *n=&p->names[i];
  if(n->valid>1)return false;
  if(!n->valid){if(n->view_id||n->slot_generation||v->name_pc||v->name_size)return false;for(unsigned j=0;j<65;j++)if(n->code_sha256[j])return false;continue;}
  const ScummCodeView *view=scumm_view_get(registry,n->view_id);
  if(!view||!view->resource||!view->resource->bytes||view->resource->version!=version||view->resource->dialect!=SCUMM_DIALECT_CLASSIC||!hashok(n->code_sha256)||!hashok(view->resource->sha256)||memcmp(n->code_sha256,view->body_sha256,65)||view->body_offset>view->resource->size||view->body_size>view->resource->size-view->body_offset||v->name_pc>=view->body_size||v->name_size>=view->body_size-v->name_pc||!digest(view->resource->bytes,view->resource->size,view->resource->sha256,opaque)||!digest(view->resource->bytes+view->body_offset,view->body_size,view->body_sha256,opaque))return false;
  TextLogicRequest q={.source={.kind=3,.id=n->view_id,.resource_kind=view->resource->kind,.resource_id=view->resource->id,.body_offset=view->body_offset,.body_size=view->body_size},.version=version,.dialect=TEXT_CLASSIC,.format=TEXT_RESOURCE_STRING,.bytes=view->resource->bytes+view->body_offset,.size=view->body_size,.start=v->name_pc,.instruction_pc=v->name_pc};memcpy(q.source.code_sha256,view->body_sha256,65);memcpy(q.source.resource_sha256,view->resource->sha256,65);
  size_t cap=(size_t)v->name_size+1;TextLogicToken *tokens=malloc(cap*sizeof(*tokens));if(!tokens)return false;TextLogicResult result;bool ok=text_logic_scan(&q,tokens,cap,&result)==TEXT_LOGIC_OK&&result.encoded_size==cap;free(tokens);if(!ok)return false;
 }
 return true;
}
bool verb_authority_init(VerbAuthority *out,ScummRuntime *runtime,ScummVerbProvenance *prov,const ScummViewRegistry *views,uint8_t version,const char hash[65],const ScummVerb initial[SCUMM_VERBS],const ScummVerbProvenance *initial_prov,uint64_t epoch,VerbAuthorityDigest digest,void *opaque){
 if(!out||!runtime||!prov||!views||version<1||version>2||!hashok(hash)||!epoch||!seedok(views,version,initial,initial_prov,digest,opaque))return false;
 VerbAuthority next={.runtime=runtime,.provenance=prov,.views=views,.version=version,.epoch=epoch};memcpy(next.catalog_sha256,hash,65);memcpy(next.initial,initial,sizeof(next.initial));next.initial_provenance=*initial_prov;
 memcpy(runtime->verbs,next.initial,sizeof(next.initial));*prov=next.initial_provenance;*out=next;return true;
}
bool verb_authority_reset_prepare(VerbAuthority *c,uint64_t epoch,VerbAuthorityDigest digest,void *opaque,VerbAuthorityResetPlan *out){
 if(!c||!out||!c->runtime||!c->provenance||epoch<=c->epoch||c->generation==UINT64_MAX||!seedok(c->views,c->version,c->initial,&c->initial_provenance,digest,opaque))return false;
 VerbAuthorityResetPlan p={.owner=c,.runtime=c->runtime,.provenance=c->provenance,.views=c->views,.old_epoch=c->epoch,.old_generation=c->generation,.new_epoch=epoch,.version=c->version};memcpy(p.catalog_sha256,c->catalog_sha256,65);memcpy(p.seed,c->initial,sizeof p.seed);p.seed_provenance=c->initial_provenance;*out=p;return true;
}
bool verb_authority_reset_ready(const VerbAuthorityResetPlan *p){return p&&p->owner&&p->owner->runtime==p->runtime&&p->runtime&&p->owner->provenance==p->provenance&&p->provenance&&p->owner->views==p->views&&p->owner->version==p->version&&!memcmp(p->owner->catalog_sha256,p->catalog_sha256,65)&&!memcmp(p->owner->initial,p->seed,sizeof p->seed)&&!memcmp(&p->owner->initial_provenance,&p->seed_provenance,sizeof p->seed_provenance)&&p->owner->epoch==p->old_epoch&&p->owner->generation==p->old_generation&&p->old_generation!=UINT64_MAX&&p->new_epoch>p->old_epoch;}
void verb_authority_reset_apply(const VerbAuthorityResetPlan *p){VerbAuthority *c=p->owner;memcpy(c->runtime->verbs,p->seed,sizeof p->seed);*c->provenance=p->seed_provenance;c->epoch=p->new_epoch;c->generation=p->old_generation+1;}
bool verb_authority_reset(VerbAuthority *c,uint64_t epoch,VerbAuthorityDigest digest,void *opaque){VerbAuthorityResetPlan p;if(!verb_authority_reset_prepare(c,epoch,digest,opaque,&p)||!verb_authority_reset_ready(&p))return false;verb_authority_reset_apply(&p);return true;}
static void put(uint8_t **p,uint64_t v,unsigned n){for(unsigned i=0;i<n;i++)*(*p)++=(uint8_t)(v>>(8*i));}
bool verb_authority_snapshot(const VerbAuthority *c,uint8_t *out,size_t size){
 if(!c||!out||size<VERB_AUTHORITY_SNAPSHOT_SIZE||!c->runtime||!c->provenance||!hashok(c->catalog_sha256)||c->version<1||c->version>2||!c->epoch)return false;
 /* Verify structure before writing so malformed presence cannot yield partial output. */
 for(unsigned i=0;i<SCUMM_VERBS;i++){const ScummVerbNameSource *s=&c->provenance->names[i];if(s->valid>1||(s->valid&&(!s->view_id||!hashok(s->code_sha256))))return false;if(!s->valid){if(s->view_id||s->slot_generation||c->runtime->verbs[i].name_pc||c->runtime->verbs[i].name_size)return false;for(unsigned j=0;j<65;j++)if(s->code_sha256[j])return false;}}
 uint8_t *p=out;memcpy(p,"VBT1",4);p+=4;*p++=c->version;put(&p,c->epoch,8);put(&p,c->generation,8);memcpy(p,c->catalog_sha256,64);p+=64;put(&p,c->runtime->ui_revision,8);*p++=c->runtime->user_state;
 for(unsigned i=0;i<SCUMM_VERBS;i++){const ScummVerb *v=&c->runtime->verbs[i];const ScummVerbNameSource *s=&c->provenance->names[i];put(&p,v->id,2);put(&p,v->x,2);put(&p,v->y,2);put(&p,v->saveid,2);put(&p,v->imgindex,2);*p++=v->color;*p++=v->hicolor;*p++=v->dimcolor;*p++=v->type;*p++=v->charset;*p++=v->mode;*p++=v->key;*p++=v->center;*p++=v->prep;put(&p,v->name_pc,4);put(&p,v->name_size,2);*p++=s->valid;put(&p,s->view_id,4);put(&p,s->slot_generation,8);if(s->valid)memcpy(p,s->code_sha256,64);else memset(p,0,64);p+=64;}
 return (size_t)(p-out)==VERB_AUTHORITY_SNAPSHOT_SIZE;
}
