/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/full_runtime.h"
#include <assert.h>
#include <stdint.h>
#include <string.h>

int main(void)
{
 int32_t vars[512]={0};ScummFullState full={.vars=vars,.variable_count=512,.cutscene_exit_key=-1};ScummState cpu={0};ScummFullCapture cap;
 const uint8_t arithmetic[]={0x1a,20,0xff,0xff,0x5a,20,2,0,0};
 assert(scumm_full_execute(2,0,arithmetic,sizeof(arithmetic),&cpu,&full,&cap));
 assert(vars[20]==-1 && cap.after==-1 && cap.resolved[1]==-1);
 assert(scumm_full_execute(2,0,arithmetic,sizeof(arithmetic),&cpu,&full,&cap));
 assert(vars[20]==1 && cap.before==-1 && cap.after==1);
 assert(scumm_full_execute(2,0,arithmetic,sizeof(arithmetic),&cpu,&full,&cap));
 assert(cpu.status==S_RETURN && cpu.retired==3);
 const uint8_t indirect[]={0x9a,21,14,0};cpu=(ScummState){0};vars[14]=258;vars[258]=70000;
 assert(scumm_full_execute(2,0,indirect,sizeof(indirect),&cpu,&full,&cap));assert(vars[21]==70000);
 cpu=(ScummState){0};vars[14]=-1;assert(!scumm_full_execute(2,0,indirect,sizeof(indirect),&cpu,&full,&cap));
 assert(cpu.fault==S_BAD_VAR && cpu.pc==0 && cpu.retired==0 && vars[21]==70000);
 const uint8_t hook[]={0x1a,40,4,0,0x5a,40,4,0};cpu=(ScummState){0};full.cutscene_exit_key=40;
 assert(scumm_full_execute(2,0,hook,sizeof(hook),&cpu,&full,&cap));assert(vars[40]==27);
 assert(scumm_full_execute(2,0,hook,sizeof(hook),&cpu,&full,&cap));assert(vars[40]==31);
 const uint8_t bit[]={0x5b,0,0,0,22};cpu=(ScummState){0};vars[0]=0;vars[22]=256;
 assert(scumm_full_execute(2,0,bit,sizeof(bit),&cpu,&full,&cap));assert(vars[0]==1);
 const uint8_t high_base[]={0x1b,0x00,0x80,0,1};cpu=(ScummState){0};
 int32_t large[4096]={0};ScummFullState large_full={.vars=large,.variable_count=4096,.cutscene_exit_key=-1};
 assert(scumm_full_execute(2,0,high_base,sizeof(high_base),&cpu,&large_full,&cap));
 assert(large[2048]==1 && cap.resolved[0]==32768);
 ObjectLogicEntry object_entries[2]={{0,0,OBJECT_LOGIC_FOREGROUND,true},{1,1,OBJECT_LOGIC_FOREGROUND,true}};
 uint8_t owner[2]={0,7}, object_state[2]={0,0};
 full.object_catalog=(ObjectLogicCatalog){object_entries,2};
 full.object_tables=(ObjectLogicTables){owner,object_state,2};
 const uint8_t object_code[]={0x27,1,0,0x67,1,0,0};cpu=(ScummState){0};
 assert(scumm_full_execute(2,0,object_code,sizeof(object_code),&cpu,&full,&cap));
 assert(object_state[1]==4 && cap.has_object_change && cap.object_change.before==0 && cap.object_change.after==4);
 assert(scumm_full_execute(2,0,object_code,sizeof(object_code),&cpu,&full,&cap));
 assert(object_state[1]==0 && cap.has_object_change && cap.object_change.before==4 && cap.object_change.after==0);
 const uint8_t v0[]={0x1a,20,255,0x46,20};cpu=(ScummState){0};
 assert(scumm_full_execute(0,0,v0,sizeof(v0),&cpu,&full,&cap));assert(vars[20]==255);
 assert(scumm_full_execute(0,0,v0,sizeof(v0),&cpu,&full,&cap));assert(vars[20]==256);
 return 0;
}
