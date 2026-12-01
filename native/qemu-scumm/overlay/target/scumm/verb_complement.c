/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_complement.h"
#include "text_logic.h"
#include <stdlib.h>
#include <string.h>
/* script_v2.cpp:829–926, verbs.cpp:968–987,1101–1185,1276–1292. */
static bool hashok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static bool complement_init(VerbComplement *c,ScummRuntime *r,ScummVerbProvenance *p,const ScummViewRegistry *v,uint8_t version,const char hash[65],const VerbComplementSlot slots[SCUMM_VERBS],uint16_t mouse,uint64_t epoch,bool full){
 if(!c||!r||!p||!v||(!full&&!r->enabled)||version<1||version>2||!hashok(hash)||!slots||mouse>=SCUMM_VERBS||!epoch)return false;
 VerbComplement n={.runtime=r,.provenance=p,.views=v,.verb_mouse_over=mouse,.initial_verb_mouse_over=mouse,.epoch=epoch,.version=version,.full_authority=full};memcpy(n.catalog_sha256,hash,65);memcpy(n.current,slots,sizeof n.current);memcpy(n.initial,slots,sizeof n.initial);*c=n;return true;
}
bool verb_complement_init(VerbComplement *c,ScummRuntime *r,ScummVerbProvenance *p,const ScummViewRegistry *v,uint8_t version,const char hash[65],const VerbComplementSlot slots[SCUMM_VERBS],uint16_t mouse,uint64_t epoch){return complement_init(c,r,p,v,version,hash,slots,mouse,epoch,false);}
bool verb_complement_init_full(VerbComplement *c,ScummRuntime *r,ScummVerbProvenance *p,const ScummViewRegistry *v,uint8_t version,const char hash[65],const VerbComplementSlot slots[SCUMM_VERBS],uint16_t mouse,uint64_t epoch){return complement_init(c,r,p,v,version,hash,slots,mouse,epoch,true);}
bool verb_complement_reset(VerbComplement *c,uint64_t epoch){if(!c||epoch<=c->epoch||c->generation==UINT64_MAX)return false;memcpy(c->current,c->initial,sizeof c->current);c->verb_mouse_over=c->initial_verb_mouse_over;c->epoch=epoch;c->generation++;return true;}
static bool name_ok(const VerbComplement *c,unsigned slot){
 const ScummVerb *verb=&c->runtime->verbs[slot];const ScummVerbNameSource *source=&c->provenance->names[slot];
 if(!source->valid)return verb->name_pc==0&&verb->name_size==0;
 const ScummCodeView *v=scumm_view_get(c->views,source->view_id);if(!v||!v->resource||!v->resource->bytes||v->resource->version!=c->version||v->resource->dialect!=SCUMM_DIALECT_CLASSIC||memcmp(v->body_sha256,source->code_sha256,65)||v->body_offset>v->resource->size||v->body_size>v->resource->size-v->body_offset||verb->name_pc>=v->body_size||verb->name_size>=v->body_size-verb->name_pc)return false;
 TextLogicSource src={.kind=3,.id=source->view_id,.resource_kind=v->resource->kind,.resource_id=v->resource->id,.body_offset=v->body_offset,.body_size=v->body_size};memcpy(src.code_sha256,v->body_sha256,65);memcpy(src.resource_sha256,v->resource->sha256,65);
 TextLogicRequest req={.source=src,.version=c->version,.dialect=TEXT_CLASSIC,.format=TEXT_RESOURCE_STRING,.bytes=v->resource->bytes+v->body_offset,.size=v->body_size,.start=verb->name_pc,.instruction_pc=verb->name_pc};
 size_t cap=(size_t)verb->name_size+1;TextLogicToken *tokens=malloc(cap*sizeof *tokens);if(!tokens)return false;TextLogicResult result;bool ok=text_logic_scan(&req,tokens,cap,&result)==TEXT_LOGIC_OK&&result.encoded_size==cap;free(tokens);return ok;
}
VerbComplementStatus verb_complement_plan(const VerbComplement *c,const VerbComplementRequest *q,VerbComplementVerify verify,void *opaque,VerbComplementPlan *out){
 if(!c||!q||!verify||!out||!c->runtime||!c->provenance||!c->views||q->resolved_count>SCUMM_ARG_MAX||!hashok(q->catalog_sha256)||!hashok(q->code_sha256))return VC_INVALID;
 if(q->epoch!=c->epoch||q->generation!=c->generation||q->profile.version!=c->version||q->profile.dialect!=SCUMM_DIALECT_CLASSIC||strcmp(q->catalog_sha256,c->catalog_sha256)||!verify(q,opaque))return VC_STALE;
 if(c->generation==UINT64_MAX||c->runtime->ui_revision==UINT64_MAX)return VC_CAPACITY;
 if(q->insn.subop!=0&&q->insn.subop!=255)return VC_NEEDS_CREATE;
 ScummVerbPlan base;enum ScummVerbResult result=(c->full_authority?scumm_verb_plan_full:scumm_verb_plan)(&q->profile,&q->insn,q->code,q->code_size,q->resolved,q->resolved_count,NULL,c->runtime,c->provenance,&base);
 if(result==VERB_LOGIC_INVALID)return VC_INVALID;if(result==VERB_LOGIC_COUNTER_EXHAUSTED)return VC_CAPACITY;if(result!=VERB_LOGIC_OK)return VC_STALE;
 if(c->runtime->user_state&0x80)return VC_NEEDS_HOVER;
 if(base.slot&&c->current[base.slot].old_left!=-1)return VC_NEEDS_DRAW;
 if(base.operation==255&&base.slot&&base.after.id&&base.after.mode&&!base.after.saveid)return VC_NEEDS_DRAW;
 if(base.operation==0&&!name_ok(c,base.slot))return VC_NEEDS_NAME_SOURCE;
 VerbComplementPlan p={.request=*q,.verb=base,.before=c->current[base.slot],.mouse_over=c->verb_mouse_over,.user_state=c->runtime->user_state,.revision=c->runtime->ui_revision,.draw_calls=base.redraw_calls,.hover_calls=base.hover_calls};*out=p;return VC_READY;
}
VerbComplementStatus verb_complement_commit(VerbComplement *c,const VerbComplementRequest *q,VerbComplementVerify verify,void *opaque,const VerbComplementPlan *expected){
 if(!c||!expected)return VC_INVALID;VerbComplementPlan fresh;VerbComplementStatus s=verb_complement_plan(c,q,verify,opaque,&fresh);if(s!=VC_READY)return s;
 if(expected->request.epoch!=q->epoch||expected->request.generation!=q->generation||expected->request.view_id!=q->view_id||expected->request.slot!=q->slot||expected->request.slot_generation!=q->slot_generation||expected->request.code!=q->code||expected->request.code_size!=q->code_size||expected->request.resolved_count!=q->resolved_count||memcmp(expected->request.resolved,q->resolved,q->resolved_count*sizeof(q->resolved[0]))||strcmp(expected->request.catalog_sha256,q->catalog_sha256)||strcmp(expected->request.code_sha256,q->code_sha256)||memcmp(&fresh.verb,&expected->verb,sizeof fresh.verb)||memcmp(&fresh.before,&expected->before,sizeof fresh.before)||fresh.mouse_over!=expected->mouse_over||fresh.user_state!=expected->user_state||fresh.revision!=expected->revision)return VC_STALE;
 /* Stage both existing authorities privately. Name absence is represented by
  * the actual provenance/table nuke, not an external success token. */
 ScummRuntime runtime=*c->runtime;ScummVerbProvenance provenance=*c->provenance;
 if((c->full_authority?scumm_verb_commit_full:scumm_verb_commit)(&fresh.verb,&runtime,&provenance)!=VERB_LOGIC_OK)return VC_STALE;
 *c->runtime=runtime;*c->provenance=provenance;c->generation++;return VC_READY;
}
static void put16(uint8_t **p,uint16_t v){*(*p)++=(uint8_t)v;*(*p)++=(uint8_t)(v>>8);}
static void put64(uint8_t **p,uint64_t v){for(unsigned i=0;i<8;i++)*(*p)++=(uint8_t)(v>>(i*8));}
bool verb_complement_snapshot(const VerbComplement *c,uint8_t *out,size_t size){
 if(!c||!out||size<VERB_COMPLEMENT_SNAPSHOT_SIZE||!hashok(c->catalog_sha256)||c->verb_mouse_over>=SCUMM_VERBS)return false;
 uint8_t *p=out;memcpy(p,"VCP1",4);p+=4;*p++=c->version;put64(&p,c->epoch);put64(&p,c->generation);memcpy(p,c->catalog_sha256,64);p+=64;put16(&p,c->verb_mouse_over);
 for(unsigned i=0;i<SCUMM_VERBS;i++){const VerbComplementSlot *s=&c->current[i];put16(&p,(uint16_t)s->cur_right);put16(&p,(uint16_t)s->cur_bottom);put16(&p,(uint16_t)s->old_left);put16(&p,(uint16_t)s->old_top);put16(&p,(uint16_t)s->old_right);put16(&p,(uint16_t)s->old_bottom);put16(&p,(uint16_t)s->orig_left);*p++=s->background_color;}
 return (size_t)(p-out)==VERB_COMPLEMENT_SNAPSHOT_SIZE;
}
