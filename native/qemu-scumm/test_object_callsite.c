/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_callsite.h"
#include <assert.h>
#include <string.h>
int main(void) {
 int32_t vars[256]={0};ObjectContextRuntime context={.epoch=9};ScummFullState full={.vars=vars,.variable_count=256,.view_id=7,.active_slot=2,.active_generation=11,.object_context=&context};
 memset(full.active_code_sha256,'a',64);full.active_code_sha256[64]=0;
 uint8_t code[]={0x0b,3,0,2};ObjectCpuCallsite live={.version=2,.dialect=0,.code=code,.size=sizeof code,.full=&full,.pc=0};memset(live.catalog_sha256,'b',64);live.catalog_sha256[64]=0;
 ObjectContextCallsite c={.version=2,.dialect=0,.operation=OI_SET_PREPOSITION,.resolved_id=3,.resolved_secondary=2,.view_id=7,.pc=0,.next_pc=4,.slot=2,.slot_generation=11,.object_epoch=9};
 memcpy(c.code_sha256,full.active_code_sha256,65);memcpy(c.catalog_sha256,live.catalog_sha256,65);
 assert(object_cpu_validate_callsite(&c,&live));c.slot_generation++;assert(!object_cpu_validate_callsite(&c,&live));c.slot_generation--;
 c.resolved_id=4;assert(!object_cpu_validate_callsite(&c,&live));c.resolved_id=3;code[3]=3;assert(!object_cpu_validate_callsite(&c,&live));code[3]=2;
 live.size=3;assert(!object_cpu_validate_callsite(&c,&live));live.size=4;
 uint8_t indirect[]={0x8b,4,2};live.code=indirect;live.size=3;c.next_pc=3;c.resolved_id=258;vars[4]=258;
 assert(object_cpu_validate_callsite(&c,&live));vars[4]=2;assert(!object_cpu_validate_callsite(&c,&live));
 uint8_t getter[]={0x6c,5,3,0};live.code=getter;live.size=4;c.operation=OI_GET_PREPOSITION;c.resolved_id=3;c.resolved_secondary=0;c.next_pc=4;live.destination=5;
 assert(object_cpu_validate_callsite(&c,&live));getter[1]=6;assert(!object_cpu_validate_callsite(&c,&live));getter[1]=5;getter[2]=4;assert(!object_cpu_validate_callsite(&c,&live));
 uint8_t cls[]={0x1d,3,0,2,0,0};live.code=cls;live.size=6;c.operation=OI_CLASS_TEST;c.resolved_id=3;c.resolved_secondary=2;c.next_pc=6;
 assert(object_cpu_validate_callsite(&c,&live));cls[3]=3;assert(!object_cpu_validate_callsite(&c,&live));
 return 0;
}
