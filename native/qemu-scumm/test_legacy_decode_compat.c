/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/early.h"
#include <assert.h>
#include <stdint.h>

int main(void)
{
    ScummInsn instruction;
    const uint8_t truncated_music[] = {0x02};
    assert(!scumm_decode(2, truncated_music, sizeof(truncated_music), 0, &instruction));
    assert(instruction.fault == S_OPCODE);
    assert(!scumm_decode_profile(2, SCUMM_DIALECT_CLASSIC, truncated_music,
                                 sizeof(truncated_music), 0, &instruction));
    assert(instruction.fault == S_TRUNCATED);
    const uint8_t actor[] = {0x01, 2, 5, 7};
    assert(scumm_decode(2, actor, sizeof(actor), 0, &instruction));
    assert(instruction.op == S_PLACE && instruction.size == 4);
    assert(scumm_decode_profile(2, SCUMM_DIALECT_CLASSIC, actor, sizeof(actor), 0, &instruction));
    assert(instruction.op == S_DECODED_UNIMPLEMENTED && instruction.size == 4);
    const uint8_t v0_state[] = {0x4f, 5};
    assert(scumm_decode(0, v0_state, sizeof(v0_state), 0, &instruction));
    assert(instruction.size == 2 && instruction.count == 1);
    assert(scumm_decode_profile(0, SCUMM_DIALECT_CLASSIC, v0_state, sizeof(v0_state), 0, &instruction));
    assert(instruction.size == 1 && instruction.count == 0);
    const uint8_t override[] = {0x58, 0x18, 0, 0};
    assert(scumm_decode(2, override, sizeof(override), 0, &instruction));
    assert(instruction.op == S_OVERRIDE && instruction.size == 4);
    const uint8_t actor_escape[] = {0x13, 2, 0, 3, 0x4e, 0xff, 4, 0, 0, 0};
    const uint8_t verb_escape[] = {0x7a, 1, 1, 2, 3, 4, 0x4e, 0xff, 4, 0, 0, 0};
    const uint8_t print_text[] = {0xd8, 0x41, 0x84, 0, 0};
    for (unsigned version = 1; version <= 2; ++version) {
        assert(scumm_decode(version, actor_escape, sizeof(actor_escape), 0, &instruction));
        assert(instruction.size == 8 && instruction.payload_pc == 4 && instruction.payload_size == 3);
        assert(scumm_decode(version, verb_escape, sizeof(verb_escape), 0, &instruction));
        assert(instruction.size == 12 && instruction.payload_pc == 2 && instruction.payload_size == 10);
        assert(scumm_decode(version, print_text, sizeof(print_text), 0, &instruction));
        assert(instruction.size == 5 && instruction.payload_pc == 1 && instruction.payload_size == 4);
    }
    return 0;
}
