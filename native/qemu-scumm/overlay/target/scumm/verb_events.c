/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_events.h"
#include <stdlib.h>
#include <string.h>
static bool bound_plan(const VerbComplementRequest *q,void *opaque){(void)q;(void)opaque;return true;}
static void scalar(ScummTxnBatch *b,unsigned field,unsigned slot,uint64_t before,uint64_t after,const char hash[65]){
 if(before==after)return;ScummChange v={.domain=SCUMM_CHANGE_VERB,.field=field,.subject=slot,.before=before,.after=after};memcpy(v.source_sha256,hash,65);(void)scumm_txn_change(b,&v);
}
bool verb_events(ScummTxnBatch *b,const VerbComplement *c,const VerbComplement *prior,const VerbComplementPlan *p,VerbEventsVerifyPost verify,void *opaque){
 if(!b||!c||!prior||!prior->runtime||!prior->provenance||!p||!verify||!c->runtime||!c->provenance||!c->views||p->verb.slot>=SCUMM_VERBS||p->request.generation==UINT64_MAX||p->revision==UINT64_MAX||c->generation!=p->request.generation+1||c->epoch!=p->request.epoch||c->runtime->ui_revision!=p->revision+1||c->runtime->user_state!=p->user_state||c->verb_mouse_over!=p->mouse_over||memcmp(&c->current[p->verb.slot],&p->before,sizeof p->before)||memcmp(&c->runtime->verbs[p->verb.slot],&p->verb.after,sizeof p->verb.after)||memcmp(&c->provenance->names[p->verb.slot],&p->verb.after_source,sizeof p->verb.after_source)||b->total>SIZE_MAX-4)return false;
 VerbComplementPlan fresh;
 if(!verify(p,opaque)||prior->epoch!=p->request.epoch||prior->generation!=p->request.generation||prior->runtime->ui_revision!=p->revision||prior->runtime->user_state!=p->user_state||prior->verb_mouse_over!=p->mouse_over||strcmp(prior->catalog_sha256,c->catalog_sha256)||verb_complement_plan(prior,&p->request,bound_plan,NULL,&fresh)!=VC_READY||memcmp(&fresh.verb,&p->verb,sizeof fresh.verb)||memcmp(&fresh.before,&p->before,sizeof fresh.before)||fresh.mouse_over!=p->mouse_over||fresh.user_state!=p->user_state||fresh.revision!=p->revision||fresh.draw_calls!=p->draw_calls||fresh.hover_calls!=p->hover_calls)return false;
 if(memcmp(prior->current,c->current,sizeof prior->current))return false;
 for(unsigned i=0;i<SCUMM_VERBS;i++)if(i!=p->verb.slot&&(memcmp(&prior->runtime->verbs[i],&c->runtime->verbs[i],sizeof c->runtime->verbs[i])||memcmp(&prior->provenance->names[i],&c->provenance->names[i],sizeof c->provenance->names[i])))return false;
 unsigned slot=p->verb.slot;const ScummVerb *a=&p->verb.before,*z=&p->verb.after;const ScummVerbNameSource *src=&p->verb.before_source;
 if(p->verb.operation==0){
  scalar(b,SCUMM_VERB_ID,slot,a->id,z->id,c->catalog_sha256);
  scalar(b,SCUMM_VERB_MODE,slot,a->mode,z->mode,c->catalog_sha256);
  if(src->valid){ScummChange v={.domain=SCUMM_CHANGE_VERB,.field=SCUMM_VERB_NAME_SPAN,.subject=slot,.value_kind=SCUMM_VALUE_SPAN,.source_id=src->view_id,.before_source_id=src->view_id,.before_span=a->name_pc,.before_size=a->name_size,.before_text_slot_generation=src->slot_generation};memcpy(v.source_sha256,src->code_sha256,65);memcpy(v.before_source_sha256,src->code_sha256,65);(void)scumm_txn_change(b,&v);}
  scalar(b,SCUMM_VERB_SAVEID,slot,a->saveid,z->saveid,c->catalog_sha256);
 }else if(p->verb.operation==255)scalar(b,SCUMM_VERB_MODE,slot,a->mode,z->mode,c->catalog_sha256);else return false;
 return true;
}
