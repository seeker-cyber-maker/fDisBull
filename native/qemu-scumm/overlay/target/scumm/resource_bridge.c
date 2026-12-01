/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "cpu.h"
#include "handler_registry.h"

static bool verify_bytes(const uint8_t *bytes, uint32_t size,
                         const char *expected, void *opaque)
{
    g_autofree char *actual = g_compute_checksum_for_data(G_CHECKSUM_SHA256, bytes, size);
    return actual && !strcmp(actual, expected);
}

static uint16_t lookup_handler(unsigned version, unsigned opcode, void *opaque)
{
    return scumm_opcode_handler_id(version, opcode);
}

static bool validate_instruction(const FullResourceCallsite *call, void *opaque)
{
    ScummCPU *cpu = opaque;
    ScummInsn insn;
    int32_t value;
    const uint8_t *code = scumm_active_code(cpu);

    if (call->code_bytes != code || call->active_view_id != cpu->env.view_id ||
        call->pc != cpu->env.state.pc || call->code_size != cpu->env.code_size ||
        !scumm_full_decode(call->version, call->dialect, code, call->code_size,
                           call->pc, &cpu->full, &insn) ||
        insn.handler_id != call->handler_id || insn.opcode != call->opcode ||
        insn.next != call->next_pc || !insn.count ||
        !scumm_full_resolve(call->version, &cpu->full, &insn.arg[0], &value) ||
        value != call->resolved_id) {
        return false;
    }
    return call->handler_id != FULL_RESOURCE_H_O2_ROUTINES ||
           (insn.count == 2 && insn.arg[1].kind == S_IMM &&
            insn.arg[1].value == call->subop);
}

/* Prepare in separate storage. Architectural state changes only after the
 * normal instruction executor has retired the same source instruction. */
bool scumm_resource_prepare(ScummCPU *cpu)
{
    ScummFullState *full = &cpu->full;
    ScummInsn insn;
    int32_t value;
    const uint8_t *code = scumm_active_code(cpu);
    FullResourceCallsite call = {0};
    FullResourceRuntime shadow;
    enum FullResourceStatus status;
    size_t count;

    full->resource_prepared = false;
    memset(&full->resource_event, 0, sizeof(full->resource_event));
    if (!scumm_full_decode(cpu->env.version, cpu->env.dialect, code,
                           cpu->env.code_size, cpu->env.state.pc, full, &insn) ||
        !scumm_full_resource_handler(cpu->env.version, insn.handler_id)) {
        return true;
    }
    full->resource_status = FULL_RESOURCE_OK;
    /* Let the common executor report malformed operands and counter faults. */
    if (!insn.count || !scumm_full_resolve(cpu->env.version, full, &insn.arg[0], &value) ||
        cpu->env.state.retired == UINT64_MAX) {
        return true;
    }
    if (!full->resource_context_enabled) {
        bool room_load = insn.handler_id == FULL_RESOURCE_H_LOAD_ROOM ||
            (insn.handler_id == FULL_RESOURCE_H_O2_ROUTINES && insn.count == 2 &&
             (insn.arg[1].value >> 4) == 3 && (insn.arg[1].value & 15) == 1);
        if (room_load && (uint16_t)value > 0x7f) {
            full->resource_status = FULL_RESOURCE_ROOM_MAPPING_REQUIRED;
            return true;
        }
        if (insn.handler_id == FULL_RESOURCE_H_O2_ROUTINES && insn.count == 2) {
            unsigned selector = insn.arg[1].value;
            unsigned kind = selector >> 4;
            unsigned op = selector & 15;
            if (!op || (kind != 2 && kind != 3 && kind != 5 && kind != 6)) {
                full->resource_status = !op ? FULL_RESOURCE_SOURCE_NOOP_ZERO_SELECTOR : FULL_RESOURCE_SOURCE_NOOP_UNSUPPORTED_TYPE;
                full->resource_prepared = true;
                return true;
            }
            if (op == 1 && (uint16_t)value == 0) {
                full->resource_status = FULL_RESOURCE_SOURCE_NOOP_ZERO_ID;
                full->resource_prepared = true;
                return true;
            }
        } else if (cpu->env.version == 0 && (uint16_t)value == 0 &&
                   (insn.handler_id == FULL_RESOURCE_H_LOAD_COSTUME ||
                    insn.handler_id == FULL_RESOURCE_H_LOAD_ROOM ||
                    insn.handler_id == FULL_RESOURCE_H_LOAD_SCRIPT ||
                    insn.handler_id == FULL_RESOURCE_H_LOAD_SOUND)) {
            full->resource_status = FULL_RESOURCE_SOURCE_NOOP_ZERO_ID;
            full->resource_prepared = true;
            return true;
        }
        full->resource_status = FULL_RESOURCE_CATALOG_CONTEXT_MISSING;
        return true;
    }
    count = full->resource_runtime.catalog.entry_count;
    memcpy(full->resource_shadow, full->resource_entries, count * sizeof(*full->resource_shadow));
    memcpy(full->resource_shadow_initial, full->resource_initial, count * sizeof(*full->resource_shadow_initial));
    shadow = full->resource_runtime;
    shadow.catalog.entries = full->resource_shadow;
    shadow.initial_entries = full->resource_shadow_initial;
    call.version = cpu->env.version;
    call.dialect = cpu->env.dialect;
    call.handler_id = insn.handler_id;
    call.opcode = insn.opcode;
    call.subop = insn.handler_id == FULL_RESOURCE_H_O2_ROUTINES && insn.count > 1 ? insn.arg[1].value : 0;
    call.resolved_id = value;
    call.game_is_maniac = full->resource_game_maniac;
    call.active_script_known = full->scheduler_enabled;
    call.active_script_present = full->scheduler_enabled;
    call.active_script_number = full->active_script;
    call.slot_generation_known = 1;
    call.slot = full->active_slot;
    call.slot_generation = full->active_generation;
    call.reset_epoch = full->resource_epoch;
    call.retired = cpu->env.state.retired;
    call.active_view_id = cpu->env.view_id;
    call.pc = insn.pc;
    call.next_pc = insn.next;
    call.code_size = cpu->env.code_size;
    call.code_bytes = code;
    call.code_sha256 = full->active_code_sha256;
    call.catalog_sha256 = cpu->full_catalog_sha256;
    status = full_resource_runtime_dispatch(&shadow, &call, lookup_handler, NULL,
        validate_instruction, cpu, verify_bytes, NULL, &full->resource_event);
    full->resource_status = status;
    switch (status) {
    case FULL_RESOURCE_OK:
    case FULL_RESOURCE_NO_CHANGE:
    case FULL_RESOURCE_ALREADY_RESIDENT:
    case FULL_RESOURCE_SOURCE_NOOP_ZERO_ID:
    case FULL_RESOURCE_SOURCE_NOOP_ZERO_SELECTOR:
    case FULL_RESOURCE_SOURCE_NOOP_UNSUPPORTED_TYPE:
    case FULL_RESOURCE_SOURCE_NOOP_MANIAC_DEMO_SOUND:
    case FULL_RESOURCE_NO_RESOURCE_OFFSET:
    case FULL_RESOURCE_SOURCE_LOCK_INVALID_INDEX_NOOP:
        full->resource_prepared = true;
        break;
    default:
        break;
    }
    return true;
}

void scumm_resource_commit(ScummCPU *cpu)
{
    ScummFullState *full = &cpu->full;
    if (!full->resource_prepared) return;
    if (!full->resource_context_enabled) {
        full->resource_prepared = false;
        return;
    }
    size_t count = full->resource_runtime.catalog.entry_count;
    memcpy(full->resource_entries, full->resource_shadow, count * sizeof(*full->resource_entries));
    for (uint32_t n = 0; n < full->resource_count; ++n) {
        int32_t index = full->resources[n].resource_alias_index;
        if (index >= 0 && (size_t)index < count) {
            full->resources[n].resident = full->resource_entries[index].resident;
        }
    }
    full->resource_prepared = false;
}
