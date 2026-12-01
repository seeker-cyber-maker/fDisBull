/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/early.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

int main(void)
{
    /* set bit 31, read it, then clear it with variable operands. */
    const uint8_t program[] = {
        0x1b, 0x10, 0x00, 15, 1,
        0x31, 20, 0x10, 0x00, 15,
        0xdb, 0x10, 0x00, 21, 22,
        0x00
    };
    ScummTrace *trace = calloc(1, sizeof(*trace));
    assert(trace);
    for (unsigned version = 1; version <= 2; ++version) {
        for (unsigned mask = 0; mask <= 3; ++mask) {
            ScummState state = {0};
            memset(trace, 0, sizeof(*trace));
            trace->mask = mask;
            trace->capacity = 16;
            state.vars[21] = 15;
            state.vars[22] = 0;
            assert(scumm_step(version, program, sizeof(program), &state, trace));
            assert(state.vars[1] == 0x8000);
            assert(scumm_step(version, program, sizeof(program), &state, trace));
            assert(state.vars[20] == 1);
            assert(scumm_step(version, program, sizeof(program), &state, trace));
            assert(state.vars[1] == 0);
            assert(scumm_step(version, program, sizeof(program), &state, trace));
            assert(state.status == S_RETURN && state.retired == 4);
            assert(trace->eligible[0] == ((mask & 1) ? 4u : 0u));
            assert(trace->eligible[1] == 0);
            if (mask & 1) {
                assert(trace->events[0].destination == 1);
                assert(trace->events[0].destination_before == 0);
                assert(trace->events[0].destination_after == 0x8000);
            }
        }
        /* The second variable operand is tested as a full value, not a byte. */
        const uint8_t wide_truth[] = {0x5b, 0, 0, 0, 22};
        ScummState wide = {0};
        wide.vars[22] = 256;
        assert(scumm_step(version, wide_truth, sizeof(wide_truth), &wide, NULL));
        assert(wide.vars[0] == 1);
        const uint8_t bad[] = {0x1b, 0xff, 0xff, 1, 1};
        ScummState state = {0};
        assert(!scumm_step(version, bad, sizeof(bad), &state, NULL));
        assert(state.status == S_FAULT && state.fault == S_BAD_VAR);
        assert(state.pc == 0 && state.retired == 0);
    }
    free(trace);
    return 0;
}
