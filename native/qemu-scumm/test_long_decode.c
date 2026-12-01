/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent canonical extent checks. Resource strings follow pinned
 * resStrLen; text/pseudoRoom use their own source framing. No executor. */
#include "overlay/target/scumm/early.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct Form {
    unsigned version;
    unsigned prefix_size;
    unsigned char prefix[6];
    bool resource_string;
} Form;

int main(void)
{
    static const Form forms[] = {
        {1,4,{0x13,1,0,3},true}, {2,4,{0x13,1,0,3},true},
        {0,2,{0x54,1},true}, {1,3,{0x54,1,0},true}, {2,3,{0x54,1,0},true},
        {1,6,{0x7a,1,10,10,0,0},true}, {2,6,{0x7a,1,10,10,0,0},true},
        {0,2,{0x14,1},false}, {0,1,{0x0d},false},
        {1,2,{0x14,1},false}, {2,2,{0x14,1},false},
        {1,1,{0xd8},false}, {2,1,{0xd8},false},
        {1,2,{0xcc,1},false}, {2,2,{0xcc,1},false},
    };
    static const size_t extents[] = {514,515,601,8193,32768,65535,65536};
    unsigned calls=0;
    for (size_t f=0;f<sizeof(forms)/sizeof(forms[0]);f++) {
        for (size_t n=0;n<sizeof(extents)/sizeof(extents[0]);n++) {
            for (unsigned offset=0;offset<=7;offset+=7) {
                size_t extent=extents[n];
                if(extent+offset>65536)extent=65536-offset;
                size_t size=extent+offset;
                unsigned char *code=malloc(size);assert(code);
                memset(code,0xee,offset);memset(code+offset,'A',extent);
                memcpy(code+offset,forms[f].prefix,forms[f].prefix_size);
                if(forms[f].resource_string) {
                    size_t escape=offset+forms[f].prefix_size+200;
                    code[escape]=255;code[escape+1]=4;
                    code[escape+2]=0;code[escape+3]=0;
                }
                code[size-1]=0;
                ScummInsn insn;
                assert(scumm_decode_profile(forms[f].version,SCUMM_DIALECT_CLASSIC,code,size,offset,&insn));
                assert(!insn.fault && insn.pc==offset && insn.size==extent && insn.next==size);
                assert(insn.payload_pc>=offset+1 && insn.payload_pc<size);
                assert(insn.payload_size<=size-insn.payload_pc);
                calls++;
                code[size-1]='A';
                assert(!scumm_decode_profile(forms[f].version,SCUMM_DIALECT_CLASSIC,code,size,offset,&insn));
                assert(insn.fault==S_TRUNCATED);
                calls++;
                free(code);
            }
        }
    }
    printf("long canonical decode checks passed: %u calls\n",calls);
    return 0;
}
