/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/set_box_flags_callsite.h"
#include "overlay/target/scumm/set_box_flags_events.h"
#include <assert.h>
#include <string.h>
static uint8_t room_bytes[51];
static bool verify_room(const uint8_t *bytes,size_t n,const char *hash,void *opaque){(void)opaque;return n==sizeof room_bytes&&hash[0]=='c'&&!memcmp(bytes,room_bytes,n);}
int main(void){
 uint8_t code[]={0xb0,40,128},copy[]={0xb0,40,128};int32_t vars[64]={0};char codehash[65],catalog[65];memset(codehash,'a',64);codehash[64]=0;memset(catalog,'b',64);catalog[64]=0;
 room_bytes[0]=sizeof room_bytes;room_bytes[21]=28;room_bytes[28]=2;room_bytes[36]=4;room_bytes[44]=8;
 ScummViewResource resource={.bytes=code,.size=sizeof code,.version=2};memcpy(resource.sha256,codehash,65);ScummCodeView view={.resource=&resource,.body_size=sizeof code};memcpy(view.body_sha256,codehash,65);ScummCodeView views[1];ScummViewRegistry registry={.views=views,.capacity=1};uint32_t id;assert(scumm_view_intern(&registry,&view,&id));
 ActorGeometryContext geometry={.room=4,.resource_id=4,.resource_view_id=12,.room_generation=2,.resource_generation=5,.box_count=2};memset(geometry.resource_sha256,'c',64);geometry.initial_flags[0]=geometry.flags[0]=4;geometry.initial_flags[1]=geometry.flags[1]=8;
 FullResourceEntry room={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=room_bytes,.size=sizeof room_bytes,.identity={.view_id=12,.generation=5}};memset(room.identity.sha256,0xcc,32);
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=id,.live_view_registry=&registry,.actor_enabled=true,.geometry_context=&geometry};memcpy(full.active_code_sha256,codehash,65);memcpy(full.actor.catalog_sha256,catalog,65);full.actor.state=(ActorLogicState){.room_context_known=true,.current_room=4,.room_generation=2,.box_count=2,.reset_epoch=5};memset(full.actor.state.room_sha256,'c',64);
 ScummState cpu={0};BoxFlagsCpuCallsite live={.full=&full,.cpu=&cpu,.code=code,.size=sizeof code,.version=2};BoxFlagsRequest q={.version=2,.code=code,.code_size=sizeof code,.view_id=id,.actor_epoch=5};memcpy(q.catalog_sha256,catalog,65);memcpy(q.code_sha256,codehash,65);
 assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&q.insn));q.resolved_count=q.insn.count;for(unsigned i=0;i<q.insn.count;i++)assert(scumm_full_resolve(2,&full,&q.insn.arg[i],&q.resolved[i]));
 BoxFlagsPlan p;assert(box_flags_plan(&geometry,&full.actor.state,&room,&q,box_flags_cpu_validate,&live,verify_room,NULL,&p)==BOX_FLAGS_OK&&p.changed);
 vars[40]=1;assert(box_flags_ready(&geometry,&full.actor.state,&room,&p,box_flags_cpu_validate,&live,verify_room,NULL)==BOX_FLAGS_STALE);vars[40]=0;
 full.actor.state.reset_epoch++;assert(box_flags_ready(&geometry,&full.actor.state,&room,&p,box_flags_cpu_validate,&live,verify_room,NULL)==BOX_FLAGS_STALE);full.actor.state.reset_epoch--;
 live.code=copy;assert(!box_flags_cpu_validate(&q,&live));live.code=code;assert(box_flags_ready(&geometry,&full.actor.state,&room,&p,box_flags_cpu_validate,&live,verify_room,NULL)==BOX_FLAGS_OK);
 box_flags_apply(&geometry,&p);cpu.pc=q.insn.next;cpu.retired=1;live.postcommit=true;
 ScummTxnIdentity identity={.source_kind=3,.pc=q.insn.pc,.source_id=q.view_id,.slot=q.slot,.slot_generation=q.slot_generation};memcpy(identity.code_sha256,codehash,65);ScummChange changes[2];ScummTxnBatch batch;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,2));
 cpu.retired=2;assert(!box_flags_events(&batch,&geometry,&full.actor.state,&room,&p,box_flags_cpu_validate,&live,verify_room,NULL)&&batch.total==0);cpu.retired=1;
 assert(box_flags_events(&batch,&geometry,&full.actor.state,&room,&p,box_flags_cpu_validate,&live,verify_room,NULL)&&batch.total==1&&changes[0].domain==SCUMM_CHANGE_GEOMETRY&&changes[0].subject==0&&changes[0].after==128);
 return 0;
}
