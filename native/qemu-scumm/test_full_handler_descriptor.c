/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_handler_descriptor.h"
#include "handler_registry.h"
#include <stdio.h>
#include <string.h>

static int bad;
static void check(int ok,const char *what){if(!ok){fprintf(stderr,"FAIL %s\n",what);++bad;}}
int main(void){
 check(full_handler_descriptor_count()==145,"145 base descriptors");
 check(full_handler_refinement_count()==15,"refinement count");
 for(unsigned v=0;v<3;v++)for(unsigned dialect=0;dialect<3;dialect++)for(unsigned op=0;op<256;op++){
  uint16_t id=scumm_opcode_handler_id(v,op);FullHandlerDescriptor d;
  check(id>0,"registry handler exists");
  if(!full_handler_descriptor(v,dialect,id,op,0,&d)){
   fprintf(stderr,"missing descriptor v%u dialect%u op%02x id%u\n",v,dialect,op,id);++bad;continue;
  }
  check(d.handler_id==id&&(d.version_mask&(1u<<v))&&(d.dialect_mask&(1u<<dialect)),"descriptor matches dispatch");
  check(d.handler_name&&d.source_file&&d.source_line,"source identity present");
  check(d.source_body_sha256&&strlen(d.source_body_sha256)==64,"body hash is sha256");
 }
 for(unsigned id=1;id<=145;id++){
  int found=0;
  for(unsigned v=0;v<3;v++)for(unsigned op=0;op<256;op++)if(scumm_opcode_handler_id(v,op)==id){FullHandlerDescriptor d;if(full_handler_descriptor(v,0,(uint16_t)id,op,0,&d))found=1;}
  check(found,"every ID has at least one dispatch descriptor");
 }
 FullHandlerDescriptor d;
 uint16_t actorops=scumm_opcode_handler_id(2,0xd3);
 check(full_handler_descriptor(2,0,actorops,0xd3,3,&d)&&d.write_domains&(UINT32_C(1)<<9),"actorOps name refines text effects");
 check(full_handler_descriptor(2,0,actorops,0xd3,1,&d)&&(d.write_domains&(UINT32_C(1)<<8)),"actorOps sound refines audio effects");
 uint16_t verbops=scumm_opcode_handler_id(2,0xfa);
 check(full_handler_descriptor(2,0,verbops,0xfa,72,&d)&&(d.write_domains&(UINT32_C(1)<<7)),"new verb selector refines resource effect");
 uint16_t roomops=scumm_opcode_handler_id(2,0x33);
 check(full_handler_descriptor(1,0,roomops,0x33,1,&d)&&(d.write_domains&(UINT32_C(1)<<5)),"room scroll refines camera effect");
 check(full_handler_descriptor(2,0,roomops,0x33,2,&d)&&(d.write_domains&(UINT32_C(1)<<7)),"v2 room color refines resource palette effect");
 uint16_t start_script=scumm_opcode_handler_id(2,0x42);
 check(full_handler_descriptor(2,0,start_script,0x42,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_SCRIPT_CALL,"start script is nested call class");
 uint16_t restart=scumm_opcode_handler_id(2,0x98);
 check(full_handler_descriptor(2,0,restart,0x98,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_CONTEXTUAL,"restart flow remains context-dependent");
 uint16_t chain_script=scumm_opcode_handler_id(2,0x4a);
 check(full_handler_descriptor(2,0,chain_script,0x4a,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_SCRIPT_TRANSFER,"chain script transfers caller");
 uint16_t random_nr=scumm_opcode_handler_id(2,0x96);
 check(full_handler_descriptor(2,0,random_nr,0x96,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_FALLTHROUGH,"random query has fallthrough flow");
 uint16_t save_load=scumm_opcode_handler_id(0,0x22);
 check(full_handler_descriptor(0,0,save_load,0x22,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_CONTEXTUAL,"save/load flow remains context-dependent");
 uint16_t sentence=scumm_opcode_handler_id(2,0xd9);
 check(full_handler_descriptor(2,0,sentence,0xd9,0,&d)&&d.control_flow==FULL_HANDLER_FLOW_CONTEXTUAL,"doSentence flow depends on selector");
 uint16_t switch_id=scumm_opcode_handler_id(2,0xab);
 check(full_handler_descriptor(2,1,switch_id,0xab,0,&d)&&(d.implicit_effect_domains&(UINT32_C(1)<<7)),"NES switch set dialect effect");
 check(full_handler_descriptor(2,2,switch_id,0xab,0,&d)&&d.implicit_effect_domains==0,"C64 switch set no-op refinement");
 check(!full_handler_descriptor(2,3,switch_id,0xab,0,&d),"bad dialect rejected");
 printf("full handler descriptors dispatch_profiles=2304 bases=%zu refinements=%zu failures=%d\n",full_handler_descriptor_count(),full_handler_refinement_count(),bad);
 return bad?1:0;
}
