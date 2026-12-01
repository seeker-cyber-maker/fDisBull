/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/source_control_flow.h"
#include <assert.h>
int main(void){
 for(unsigned version=1;version<=2;version++)for(unsigned variable=0;variable<2;variable++){
  uint8_t code[2]={(uint8_t)(variable?0xf2:0x72),45};ScummInsn i;
  assert(scumm_decode_profile(version,0,code,sizeof code,0,&i));
  assert(i.handler_id==SCUMM_HANDLER_O5_LOADROOM&&i.op==S_DECODED_UNIMPLEMENTED&&i.size==2&&i.next==2&&i.count==1);
  assert(i.arg[0].value==45&&i.arg[0].kind==(variable?S_VAR:S_IMM));
  assert(scumm_source_room_transition(version,true,&i));assert(!scumm_source_room_transition(version,false,&i));
 }
 for(unsigned opcode=0;opcode<256;opcode++){
  uint8_t code[16]={0};code[0]=(uint8_t)opcode;ScummInsn i;if(scumm_decode_profile(0,0,code,sizeof code,0,&i))assert(scumm_source_room_transition(0,true,&i)==(i.op==S_LOAD_ROOM));
 }
 return 0;
}
