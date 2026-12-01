#include "overlay/target/scumm/early.h"
#include "overlay/target/scumm/handler_registry.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>
int main(void){int bad=0;ScummInsn i;ScummState st;memset(&st,0,sizeof(st));
 /* Variable selector: preserve both alternatives without state. Long extent may be unavailable. */
 const uint8_t prefix[]={0xf9,14};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,prefix,sizeof(prefix),0,&i)||i.handler_id!=SCUMM_HANDLER_O2_DOSENTENCE||i.framing!=S_FRAME_VALUE_DEPENDENT||i.alt_count!=2||i.size!=2||i.next!=2||i.alt[0].condition!=S_FRAME_SELECTOR_FC_OR_FB||i.alt[0].fault!=S_OK||i.alt[0].size!=2||i.alt[1].condition!=S_FRAME_SELECTOR_OTHER||i.alt[1].fault!=S_TRUNCATED||i.alt[1].size!=5){fprintf(stderr,"case1 h%u f%u n%u size%u next%u a0=%u/%u/%u a1=%u/%u/%u\n",i.handler_id,i.framing,i.alt_count,i.size,i.next,i.alt[0].condition,i.alt[0].fault,i.alt[0].size,i.alt[1].condition,i.alt[1].fault,i.alt[1].size);bad++;}
 /* State-resolved indirect variable 14 selects the early 0xfc form. */
 st.vars[14]=20;st.vars[20]=0xfc;
 if(!scumm_decode_state(2,SCUMM_DIALECT_CLASSIC,prefix,sizeof(prefix),0,&st,&i)||i.framing!=S_FRAME_FIXED||i.alt_count||i.size!=2||i.next!=2||i.count!=1){fprintf(stderr,"case2 op%u f%u alt%u size%u next%u count%u\n",i.op,i.framing,i.alt_count,i.size,i.next,i.count);bad++;}
 /* A different variable value selects the normal form and decodes both words plus command. */
 const uint8_t normal[]={0xf9,1,2,3,1};memset(&st,0,sizeof(st));st.vars[1]=0x20;
 if(!scumm_decode_state(2,SCUMM_DIALECT_CLASSIC,normal,sizeof(normal),0,&st,&i)||i.framing!=S_FRAME_FIXED||i.size!=5||i.next!=5||i.count!=4||i.subop!=1){fprintf(stderr,"case3 op%u f%u size%u next%u count%u sub%u\n",i.op,i.framing,i.size,i.next,i.count,i.subop);bad++;}
 /* With the direct form, FC/FB are statically fixed short instructions. */
 const uint8_t direct_short[]={0x19,0xfb};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,direct_short,sizeof(direct_short),0,&i)||i.framing!=S_FRAME_FIXED||i.size!=2||i.count!=1){fprintf(stderr,"case4 op%u f%u size%u count%u\n",i.op,i.framing,i.size,i.count);bad++;}
 /* Direct normal operands use two-byte values and one command byte. */
 const uint8_t direct_long[]={0x19,1,0x34,0x12,0x78,0x56,2};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,direct_long,sizeof(direct_long),0,&i)||i.framing!=S_FRAME_FIXED||i.size!=7||i.count!=4||i.subop!=2||i.arg[1].width!=2||i.arg[2].width!=2){fprintf(stderr,"case5 op%u f%u size%u count%u sub%u widths%u,%u\n",i.op,i.framing,i.size,i.count,i.subop,i.arg[1].width,i.arg[2].width);bad++;}
 /* If long path is available, the static decode records both valid extents. */
 const uint8_t full[]={0xf9,14,2,3,1};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,full,sizeof(full),0,&i)||i.framing!=S_FRAME_VALUE_DEPENDENT||i.alt[1].fault!=S_OK||i.alt[1].next!=5){fprintf(stderr,"case6 op%u f%u a1 fault%u next%u size%u\n",i.op,i.framing,i.alt[1].fault,i.alt[1].next,i.alt[1].size);bad++;}
 /* Subcommands 0, 1 and 2 are all valid long forms. */
 const uint8_t sub0[]={0x19,1,0,0,0,0,0},sub1[]={0x19,1,0,0,0,0,1};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,sub0,sizeof(sub0),0,&i)||i.subop!=0||i.size!=7){fprintf(stderr,"case7 subop0 f%u size%u\n",i.fault,i.size);bad++;}
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,sub1,sizeof(sub1),0,&i)||i.subop!=1||i.size!=7){fprintf(stderr,"case8 subop1 f%u size%u\n",i.fault,i.size);bad++;}
 const uint8_t invalid_direct[]={0x19,1,0,0,0,0,3};
 if(scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,invalid_direct,sizeof(invalid_direct),0,&i)||i.fault!=S_OPCODE){fprintf(stderr,"case9 invalid direct fault%u\n",i.fault);bad++;}
 /* An invalid long form does not erase the valid early-return frame. */
 const uint8_t invalid_variable[]={0xf9,14,2,3,3};
 if(!scumm_decode_profile(2,SCUMM_DIALECT_CLASSIC,invalid_variable,sizeof(invalid_variable),0,&i)||i.alt[0].fault!=S_OK||i.alt[1].fault!=S_OPCODE){fprintf(stderr,"case10 alternatives %u/%u\n",i.alt[0].fault,i.alt[1].fault);bad++;}
 memset(&st,0,sizeof(st));st.vars[14]=20;st.vars[20]=508;st.vars[1]=2;st.vars[2]=3;
 const uint8_t full_print[]={0xf9,14,1,2,2};
 if(!scumm_decode_state(2,SCUMM_DIALECT_CLASSIC,full_print,sizeof(full_print),0,&st,&i)||i.framing!=S_FRAME_FIXED||i.subop!=2||i.size!=5){fprintf(stderr,"case11 full value 508 op%u fault%u framing%u sub%u size%u\n",i.op,i.fault,i.framing,i.subop,i.size);bad++;}
 memset(&st,0,sizeof(st));st.vars[14]=20;st.vars[20]=252;
 if(!scumm_decode_state(2,SCUMM_DIALECT_CLASSIC,full_print,sizeof(full_print),0,&st,&i)||i.framing!=S_FRAME_FIXED||i.size!=2){fprintf(stderr,"case12 full value 252 fault%u framing%u size%u\n",i.fault,i.framing,i.size);bad++;}
 printf("doSentence frame cases=12 failures=%d\n",bad);return bad?1:0;
}
