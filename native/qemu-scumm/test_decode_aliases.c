#include "overlay/target/scumm/early.h"
#include <stdio.h>
#include <stdint.h>

static int check(unsigned version, unsigned op, unsigned expected) {
 uint8_t code[1]={(uint8_t)op}; ScummInsn i;
 if(!scumm_decode(version,code,sizeof(code),0,&i)) {
  fprintf(stderr,"decode failed v%u op%02x fault=%u\n",version,op,i.fault);return 1;
 }
 if(i.op!=expected || i.size!=1 || i.next!=1 || i.count!=0) {
  fprintf(stderr,"wrong v%u op%02x got op=%u size=%u next=%u count=%u expected=%u\n",version,op,i.op,i.size,i.next,i.count,expected);return 1;
 }
 return 0;
}
int main(void){
 static const uint8_t v0stop[]={0x05,0x09,0x0a,0x19,0x23,0x2c,0x35,0x39,0x3b,0x45,0x49,0x59,0x63,0x65,0x6a,0x6c,0x79,0x7a,0x7b,0x80,0x82,0x85,0x89,0x8a,0x8d,0x96,0x99,0xa3,0xa6,0xaa,0xac,0xb5,0xb9,0xbb,0xc5,0xc9,0xd8,0xd9,0xe3,0xe6,0xea,0xec,0xf5,0xf9,0xfa,0xfb};
 static const uint8_t v0nop[]={0x50,0x72,0x86,0xd0,0xf2,0xee};
 static const uint8_t vdum[]={0x5c,0x6b,0x6e,0xdc,0xeb,0xee};
 int bad=0;
 {
  const uint8_t switch_code[]={0xab,42};ScummInsn instruction;
  if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,switch_code,sizeof(switch_code),0,&instruction)||instruction.op!=S_NOP||instruction.size!=1)bad++;
  if(!scumm_decode_profile(2,SCUMM_DIALECT_C64,switch_code,sizeof(switch_code),0,&instruction)||instruction.op!=S_NOP||instruction.size!=2)bad++;
  if(!scumm_decode_profile(2,SCUMM_DIALECT_NES,switch_code,sizeof(switch_code),0,&instruction)||instruction.op!=S_DECODED_UNIMPLEMENTED||instruction.size!=2)bad++;
 }
 for(unsigned n=0;n<sizeof(v0stop);n++)bad+=check(0,v0stop[n],S_STOP);
 for(unsigned n=0;n<sizeof(v0nop);n++)bad+=check(0,v0nop[n],S_NOP);
 for(unsigned v=1;v<=2;v++)for(unsigned n=0;n<sizeof(vdum);n++)bad+=check(v,vdum[n],S_NOP);
 printf("v0 stop=%zu v0 noop/dummy=%zu v1/v2 dummy each=%zu failures=%d\n",sizeof(v0stop),sizeof(v0nop),sizeof(vdum),bad);
 return bad?1:0;
}
