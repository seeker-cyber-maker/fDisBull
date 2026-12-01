/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Fail-closed, source-bound preflight for the bounded initial-room pilot. */
#include "qemu/osdep.h"
#include "cpu.h"

static unsigned word(const uint8_t *data, size_t offset)
{
    return data[offset] | ((unsigned)data[offset + 1] << 8);
}

const char *scumm_room_phase(unsigned phase)
{
    static const char *const names[] = {"idle",  "preflight", "instantiate_objects",
                                        "entry", "global5",   "complete", "initialize_actors"};
    return phase < G_N_ELEMENTS(names) ? names[phase] : "invalid";
}

const char *scumm_room_block_reason(unsigned reason)
{
    static const char *const names[] = {"none",
                                        "room_zero_unimplemented",
                                        "existing_room_unimplemented",
                                        "nested_transition_unimplemented",
                                        "room_unavailable",
                                        "malformed_room",
                                        "objects_unimplemented",
                                        "room_setup_unimplemented",
                                        "global5_unavailable",
                                        "slot_capacity",
                                        "script_execution_blocked",
                                        "script_execution_fault",
                                        "room_mapper_required",
                                        "actor_adjustment_unimplemented",
                                        "object_table_invalid",
                                        "dependency_unavailable"};
    return reason < G_N_ELEMENTS(names) ? names[reason] : "invalid";
}

void scumm_object_reset(ScummCPU *cpu)
{
    cpu->global_object_count = cpu->bank->object_count;
    memcpy(cpu->global_owner, cpu->bank->initial_owner, cpu->global_object_count);
    memcpy(cpu->global_state, cpu->bank->initial_state, cpu->global_object_count);
}

void scumm_room_reset(ScummCPU *cpu)
{
    bool enabled = cpu->room.enabled;
    memset(&cpu->room, 0, sizeof(cpu->room));
    cpu->room.enabled = enabled;
}

static bool reject(ScummCPU *cpu, const ScummInsn *insn, unsigned phase, unsigned reason)
{
    cpu->room.phase = phase;
    cpu->room.blocked = reason;
    cpu->runtime.blocked_reason = reason == ROOM_MAPPER ? S_BLOCK_ROOM_MAPPER : S_BLOCK_UNIMPLEMENTED;
    cpu->env.state.status = S_BLOCKED;
    cpu->env.state.fault_opcode = insn->opcode;
    return false;
}

bool scumm_room_prepare(ScummCPU *cpu, const ScummInsn *insn, uint16_t target)
{
    size_t size, directory_end, box_offset, box_count, matrix, matrix_size;
    unsigned exit_offset, entry_offset, image_offset;
    const uint8_t *data;
    unsigned free_slots = 0;

    if (cpu->room.phase == ROOM_ENTRY || cpu->room.phase == ROOM_GLOBAL5) {
        return reject(cpu, insn, cpu->room.phase, ROOM_NESTED);
    }
    scumm_room_reset(cpu);
    cpu->room.phase = ROOM_PREFLIGHT;
    cpu->room.target = target;
    cpu->room.caller_script = cpu->env.active_script;
    cpu->room.caller_pc = cpu->env.state.pc;
    if (!target) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_ZERO);
    }
    if (cpu->runtime.current_room) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_EXISTING);
    }
    if (target >= 128 && target <= 255) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MAPPER);
    }
    if (target >= SCUMM_RESOURCE_SLOTS || target >= cpu->runtime.counts[S_RES_ROOM] ||
        !cpu->runtime.resources[S_RES_ROOM][target].available) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MISSING);
    }
    size = cpu->runtime.resources[S_RES_ROOM][target].size;
    data = cpu->bank->bytes[S_RES_ROOM][target];
    g_strlcpy(cpu->room.target_sha256, cpu->bank->sha256[S_RES_ROOM][target],
              sizeof(cpu->room.target_sha256));
    if (size < 28 || word(data, 0) != size || !word(data, 4) || !word(data, 6)) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
    }
    cpu->room.width = word(data, 4);
    image_offset = word(data, 10);
    exit_offset = word(data, 24);
    entry_offset = word(data, 26);
    cpu->room.object_count = data[20];
    directory_end = 28u + 4u * data[20] + data[22] + data[23];
    if (directory_end > size || (image_offset && (image_offset < 4 || image_offset > size - 2)) ||
        (exit_offset && (exit_offset < 28 || exit_offset > size)) ||
        (entry_offset && (entry_offset < 28 || entry_offset >= size)) ||
        (exit_offset && (!entry_offset || entry_offset < exit_offset))) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
    }
    for (unsigned i = 0; i < data[20]; ++i) {
        unsigned obim = word(data, 28 + 2 * i);
        unsigned obcd = word(data, 28 + 2 * data[20] + 2 * i);
        if (obim < 4 || obim >= size || obcd < 4 || obcd > size - 6) {
            return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
        }
        unsigned extent = word(data, obcd);
        if (extent < 6 || extent > size - obcd) {
            return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
        }
        cpu->room.objects[i].id = word(data, obcd + 4);
        cpu->room.objects[i].obim_offset = obim;
        cpu->room.objects[i].obcd_offset = obcd;
        cpu->room.objects[i].obcd_size = extent;
    }
    box_offset = data[21];
    if (box_offset < 28 || box_offset >= size) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
    }
    box_count = data[box_offset];
    matrix = box_offset + 1 + box_count * 8;
    matrix_size = box_count * (box_count + 1);
    if (matrix > size || matrix_size > size - matrix) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
    }
    for (unsigned i = 0; i < box_count; ++i) {
        const uint8_t *box = data + box_offset + 1 + 8 * i;
        if (box[0] > box[1] || box[2] > box[3] || box[4] > box[5]) {
            return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
        }
    }
    if (box_count) {
        unsigned prefix = data[matrix] == 255;
        if (prefix + box_count > matrix_size) {
            return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
        }
        for (unsigned i = 0; i < box_count; ++i) {
            size_t row = prefix + box_count + data[matrix + prefix + i];
            if (row + box_count > matrix_size) {
                return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
            }
            for (unsigned j = 0; j < box_count; ++j) {
                if ((int8_t)data[matrix + row + j] >= (int)box_count) {
                    return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_MALFORMED);
                }
            }
        }
    }
    cpu->room.entry_offset = entry_offset;
    cpu->room.entry_size = entry_offset ? size - entry_offset : 0;
    if (entry_offset) {
        g_autofree char *hash = g_compute_checksum_for_data(G_CHECKSUM_SHA256, data + entry_offset,
                                                            size - entry_offset);
        g_strlcpy(cpu->room.entry_sha256, hash, sizeof(cpu->room.entry_sha256));
    }
    if (cpu->objects_enabled) {
        for (unsigned i = 0; i < cpu->room.object_count; ++i) {
            if (!cpu->room.objects[i].id ||
                cpu->room.objects[i].id >= cpu->global_object_count ||
                cpu->room.objects[i].obcd_size < 14)
                return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_OBJECT_TABLE_INVALID);
        }
        size_t dependencies = 28u + 4u * cpu->room.object_count;
        for (unsigned i = 0; i < data[22] + data[23]; ++i) {
            unsigned type = i < data[22] ? S_RES_SOUND : S_RES_SCRIPT;
            unsigned id = data[dependencies + i];
            if (id && (id >= cpu->runtime.counts[type] || !cpu->runtime.resources[type][id].available))
                return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_DEPENDENCY_MISSING);
        }
    }
    cpu->room.admitted = true;
    cpu->room.parsed = true;
    if (cpu->room.object_count && !cpu->objects_enabled) {
        return reject(cpu, insn, ROOM_OBJECTS, ROOM_OBJECTS_UNSUPPORTED);
    }
    for (unsigned i = 0; !cpu->objects_enabled && i < SCUMM_ACTORS; ++i) {
        if (cpu->env.state.actors[i].bound) {
            return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_SETUP_UNSUPPORTED);
        }
    }
    if (cpu->runtime.sentence_count ||
        (!cpu->objects_enabled && (cpu->runtime.cutscene_active || cpu->runtime.camera_mode))) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_SETUP_UNSUPPORTED);
    }
    if (!cpu->objects_enabled && (image_offset || box_count || data[22] || data[23])) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_SETUP_UNSUPPORTED);
    }
    if (cpu->runtime.counts[S_RES_SCRIPT] <= 5 ||
        !cpu->runtime.resources[S_RES_SCRIPT][5].available) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_GLOBAL5_MISSING);
    }
    for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
        if (cpu->scheduler->slots[slot].status != SCUMM_SLOT_RUNNABLE &&
            cpu->scheduler->slots[slot].starts != UINT64_MAX) {
            ++free_slots;
        }
    }
    if (free_slots < (entry_offset ? 2u : 1u) || cpu->nested_depth >= SCUMM_SCHED_MAX_CALL_DEPTH) {
        return reject(cpu, insn, ROOM_PREFLIGHT, ROOM_CAPACITY);
    }
    if (cpu->objects_enabled) {
        for (unsigned i = 1; i < SCUMM_ACTORS; ++i) {
            if (cpu->env.state.actors[i].room == target) {
                /* Object/geometry commits precede actor show/adjust in the reference.
                 * The load_room instruction stays unretired at this boundary. */
                scumm_room_commit_objects(cpu);
                return reject(cpu, insn, ROOM_ACTORS, ROOM_ACTORS_UNSUPPORTED);
            }
        }
    }
    cpu->room.blocked = ROOM_OK;
    cpu->room.request_pending = true;
    return true;
}

/* Commit source-validated headless state in reference order. Rendering and
 * actor adjustment remain separate from this logical object/geometry model. */
void scumm_room_commit_objects(ScummCPU *cpu)
{
    const uint8_t *data = cpu->bank->bytes[S_RES_ROOM][cpu->room.target];
    size_t box = data[21], count = data[box];
    size_t matrix = box + 1 + 8 * count;
    size_t dependencies = 28u + 4u * cpu->room.object_count;
    ScummState *state = &cpu->env.state;

    state->vars[36] = cpu->room.target;
    state->vars[4] = cpu->room.target;
    cpu->runtime.current_room = cpu->room.target;
    cpu->runtime.camera_mode = 0;
    cpu->runtime.full_redraw = 1;
    cpu->runtime.resources[S_RES_ROOM][cpu->room.target].resident = 1;
    cpu->room.published = true;
    cpu->room.image_offset = word(data, 10);
    cpu->room.box_count = count;
    cpu->room.matrix_size = count * (count + 1);
    memcpy(cpu->room.matrix, data + matrix, cpu->room.matrix_size);
    g_autofree char *hash = g_compute_checksum_for_data(G_CHECKSUM_SHA256,
                                                        data + matrix, cpu->room.matrix_size);
    g_strlcpy(cpu->room.matrix_sha256, hash, sizeof(cpu->room.matrix_sha256));
    for (unsigned i = 0; i < count; ++i)
        cpu->room.box_flags[i] = data[box + 1 + 8 * i + 7];
    cpu->room.geometry_initialized = true;
    cpu->room.sound_count = data[22];
    cpu->room.script_count = data[23];
    for (unsigned i = 0; i < cpu->room.sound_count; ++i) {
        unsigned id = data[dependencies + i];
        cpu->room.sound_ids[i] = id;
        if (id) cpu->runtime.resources[S_RES_SOUND][id].resident = 1;
    }
    for (unsigned i = 0; i < cpu->room.script_count; ++i) {
        unsigned id = data[dependencies + cpu->room.sound_count + i];
        cpu->room.script_ids[i] = id;
        if (id) cpu->runtime.resources[S_RES_SCRIPT][id].resident = 1;
    }
    cpu->room.dependencies_initialized = true;
    for (unsigned i = 0; i < cpu->room.object_count; ++i) {
        ScummLiveRoomObject *live = &cpu->room.live_objects[i];
        unsigned offset = cpu->room.objects[i].obcd_offset;
        live->id = cpu->room.objects[i].id;
        live->obim_offset = cpu->room.objects[i].obim_offset;
        live->obcd_offset = offset;
        live->obcd_size = cpu->room.objects[i].obcd_size;
        live->x = data[offset + 7] * 8;
        live->y = (data[offset + 8] & 0x7f) * 8;
        live->parent_state = (data[offset + 8] & 0x80) ? 8 : 0;
        live->width = data[offset + 9] * 8;
        live->parent = data[offset + 10];
        live->walk_x = data[offset + 11] * 8;
        live->walk_y = (data[offset + 12] & 0x1f) * 8;
        live->direction = data[offset + 13] & 7;
        live->height = data[offset + 13] & 0xf8;
    }
    cpu->room.live_object_count = cpu->room.object_count;
    cpu->room.objects_initialized = true;
    state->vars[23] = 160;
    state->vars[24] = (uint16_t)(cpu->room.width - 160);
}
