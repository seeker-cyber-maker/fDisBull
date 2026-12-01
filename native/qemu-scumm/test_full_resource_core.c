/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Portable checks of the full executor's resource commit gate. */
#include <assert.h>
#include <string.h>
#include "full_runtime.h"

int main(void)
{
    const uint8_t load[] = {0x0c, 0x01, 0x21, 0x00};
    const uint8_t noop[] = {0x0c, 0x00, 0x21, 0x00};
    const uint8_t variable[] = {0x8c, 0x14, 0x21, 0x00};
    const uint8_t bad_variable[] = {0x8c, 0x0e, 0x21, 0x00};
    const uint8_t unsupported_type[] = {0x0c, 0x01, 0x11, 0x00};
    int32_t variables[128] = {0};
    ScummFullState full = {.vars = variables, .variable_count = 128};
    ScummState cpu = {0};
    ScummFullCapture capture;
    ScummInsn insn;

    assert(scumm_full_decode(2, 0, load, sizeof(load), 0, &full, &insn));
    assert(scumm_full_resource_handler(2, insn.handler_id));
    assert(!strcmp(scumm_full_execution_support(2, &insn, false, false, false), "context_required"));
    assert(!scumm_full_execute(2, 0, load, sizeof(load), &cpu, &full, &capture));
    assert(cpu.status == S_BLOCKED && cpu.pc == 0 && cpu.retired == 0);

    cpu = (ScummState){0};
    full.resource_prepared = true;
    assert(scumm_full_execute(2, 0, load, sizeof(load), &cpu, &full, &capture));
    assert(cpu.pc == 3 && cpu.retired == 1 && capture.insn.handler_id == insn.handler_id);

    cpu = (ScummState){0};
    full.resource_prepared = false;
    full.resource_status = FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX;
    assert(!scumm_full_execute(2, 0, load, sizeof(load), &cpu, &full, &capture));
    assert(cpu.status == S_FAULT && cpu.fault == S_BAD_RESOURCE && cpu.pc == 0 && cpu.retired == 0);

    assert(scumm_full_decode(2, 0, noop, sizeof(noop), 0, &full, &insn));
    assert(!strcmp(scumm_full_execution_support(2, &insn, false, false, false), "implemented"));
    assert(scumm_full_resource_static_noop(&insn));
    assert(scumm_full_decode(2, 0, variable, sizeof(variable), 0, &full, &insn));
    assert(!strcmp(scumm_full_execution_support(2, &insn, false, false, false), "conditional"));
    assert(!scumm_full_resource_static_noop(&insn));
    assert(scumm_full_decode(2, 0, unsupported_type, sizeof(unsupported_type), 0, &full, &insn));
    assert(!strcmp(scumm_full_execution_support(2, &insn, false, false, false), "implemented"));
    assert(scumm_full_resource_static_noop(&insn));
    cpu = (ScummState){0};
    full.resource_status = FULL_RESOURCE_OK;
    variables[14] = -1;
    assert(!scumm_full_execute(2, 0, bad_variable, sizeof(bad_variable), &cpu, &full, &capture));
    assert(cpu.status == S_FAULT && cpu.fault == S_BAD_VAR && cpu.pc == 0 && cpu.retired == 0);
    return 0;
}
