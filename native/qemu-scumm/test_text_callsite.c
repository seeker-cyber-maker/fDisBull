/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/text_callsite.h"
#include <assert.h>
#include <string.h>
int main(void){
 int32_t vars[128]={0};vars[40]=257;ActorLogicActor actors[2]={0};actors[1].room=2;actors[1].generation=9;
 TextPrintContext context={.plain_conversion_profile=true,.enhancements_disabled=true,.translation_disabled=true,.screen_width=320};context.current.epoch=3;
 ScummFullState full={.vars=vars,.variable_count=128,.view_id=1,.active_slot=2,.active_generation=4,.text_context=&context,.actor_enabled=true};
 memset(context.catalog_sha256,'c',64);memset(full.actor.catalog_sha256,'c',64);full.actor.state.reset_epoch=3;
 full.actor.state.actors=actors;full.actor.state.actor_count=2;full.actor.state.room_context_known=true;full.actor.state.current_room=1;
 uint8_t code[]={0x94,40,'A',0};
 ScummViewResource resource={.bytes=code,.size=sizeof code,.id=7,.kind=1};
 memset(resource.sha256,'b',64);ScummCodeView view={.resource=&resource,.body_size=sizeof code,.entry_id=9};
 memset(view.body_sha256,'a',64);TextLogicSource source={0};
 assert(text_source_from_view(&view,1,&source));
 assert(source.kind==3&&source.id==1&&source.resource_kind==1&&source.resource_id==7&&source.entry_id==9&&source.body_size==sizeof code);
 TextLogicSource unchanged=source;view.body_size++;assert(!text_source_from_view(&view,1,&source));assert(!memcmp(&source,&unchanged,sizeof source));view.body_size--;
 full.active_text_source=source;
 ScummInsn insn;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&insn));uint8_t rooms[]={0,2};
 TextPrintRequest q={.version=2,.dialect=0,.enhancements_disabled=true,.translation_disabled=true,.plain_conversion_profile=true,.room_known=true,.current_room=1,.actor_count=2,.actor_rooms=rooms,.epoch=3,.actor_generation=9,.slot_generation=4,.slot=2,.resolved_actor=257,.screen_width=320,.code=code,.code_size=sizeof code,.source=source,.insn=insn};
 TextCpuCallsite live={.full=&full,.code=code,.size=sizeof code,.pc=0,.version=2,.dialect=0};
 assert(text_cpu_validate_callsite(&q,&live));full.actor_enabled=false;assert(text_cpu_validate_base(&q,&live));assert(!text_cpu_validate_callsite(&q,&live));full.actor_enabled=true;vars[40]=1;assert(!text_cpu_validate_callsite(&q,&live));vars[40]=257;
 full.active_generation++;assert(!text_cpu_validate_callsite(&q,&live));full.active_generation--;
 full.actor.state.reset_epoch++;assert(!text_cpu_validate_callsite(&q,&live));full.actor.state.reset_epoch--;
 context.catalog_sha256[0]='d';assert(!text_cpu_validate_callsite(&q,&live));context.catalog_sha256[0]='c';
 actors[1].room=1;assert(!text_cpu_validate_callsite(&q,&live));actors[1].room=2;
 q.source.resource_sha256[0]='c';assert(!text_cpu_validate_callsite(&q,&live));q.source.resource_sha256[0]='b';
 q.insn.payload_size++;assert(!text_cpu_validate_callsite(&q,&live));q.insn.payload_size--;
 return 0;
}
