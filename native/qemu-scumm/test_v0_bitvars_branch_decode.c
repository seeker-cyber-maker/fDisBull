/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "early.h"
#include "handler_registry.h"
#include <assert.h>
#include <stdint.h>

int main(void)
{
    for (unsigned value = 0; value < 2; ++value) {
        uint8_t code[] = {0x1a,40,(uint8_t)value, 0x48,40,0,7,0,
                          0x1d,1,7,0, 0x18,4,0, 0x1d,1,7,1, 0x00};
        const uint32_t pcs[] = {0,3,8,12,15,19};
        const uint8_t opcodes[] = {0x1a,0x48,0x1d,0x18,0x1d,0x00};
        const uint16_t handlers[] = {95,89,136,93,136,105};
        const uint16_t sizes[] = {3,5,4,3,4,1};
        for (unsigned n=0;n<6;n++) {
            ScummInsn insn;
            assert(scumm_decode_profile(0,SCUMM_DIALECT_CLASSIC,code,sizeof code,pcs[n],&insn));
            assert(insn.pc==pcs[n] && insn.opcode==opcodes[n] && insn.handler_id==handlers[n]);
            assert(insn.size==sizes[n] && insn.next==pcs[n]+sizes[n]);
            if (n==1) assert(insn.op==S_EQ && insn.conditional==1 && insn.target==15);
            if (n==3) assert(insn.op==S_JUMP && insn.target==19);
        }
    }
    return 0;
}
