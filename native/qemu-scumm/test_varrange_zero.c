#include "overlay/target/scumm/early.h"
#include "overlay/target/scumm/handler_registry.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int check(unsigned op,unsigned count,unsigned n,unsigned expected_size,unsigned expected_payload){
 uint8_t *code=calloc(n?n:1,1);if(!code)return 9;code[0]=(uint8_t)op;code[2]=(uint8_t)count;ScummInsn i;
 int ok=scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,code,n,0,&i);int bad=0;
 if(!ok||i.op!=S_RANGE||i.handler_id!=scumm_opcode_handler_id(2,op)||i.size!=expected_size||i.next!=expected_size||i.payload_size!=expected_payload||i.payload_pc!=3){fprintf(stderr,"range op%02x count%u len%u -> ok%d fault%u size%u payload%u pc%u\n",op,count,n,ok,i.fault,i.size,i.payload_size,i.payload_pc);bad=1;}
 free(code);return bad;
}
int main(void){int bad=0;
 uint8_t direct_zero[]={0x26,0,0};ScummInsn i;
 if(scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,direct_zero,sizeof(direct_zero),0,&i)||i.fault!=S_BAD_VAR)bad++;
 uint8_t word_zero[]={0xa6,0,0};
 if(scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,word_zero,sizeof(word_zero),0,&i)||i.fault!=S_BAD_VAR)bad++;
 bad+=check(0x26,255,258,258,255);
 bad+=check(0xa6,255,513,513,510);
 uint8_t *shortcode=calloc(512,1);if(!shortcode)return 9;shortcode[0]=0xa6;shortcode[2]=255;if(scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,shortcode,512,0,&i)||i.fault!=S_TRUNCATED)bad++;free(shortcode);
 printf("setVarRange bounded count cases=5 failures=%d\n",bad);return bad?1:0;
}
