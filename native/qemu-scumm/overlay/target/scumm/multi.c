/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Bounded asynchronous v2 global scheduling. No recursive CPU entry. */
#include "qemu/osdep.h"
#include "cpu.h"
#include "handler_registry.h"

uint32_t scumm_full_script_view(const ScummCPU *cpu, uint16_t id)
{
    if (id == cpu->full.root_script_id) return 1;
    for (uint32_t n = 0; n < cpu->full.resource_count; ++n) {
        if (cpu->full.resources[n].source.id == id) return cpu->full.resources[n].view_id;
    }
    return 0;
}

const uint8_t *scumm_active_code(const ScummCPU *cpu)
{
    if (cpu->env.full_mode) {
        const ScummCodeView *view = scumm_view_get(&cpu->full_registry, cpu->env.view_id);
        return view->resource->bytes + view->body_offset;
    }
    if (!cpu->env.multiglobal) {
        return cpu->code;
    }
    if (cpu->env.active_script >= 256) {
        unsigned room = cpu->env.active_script - 256;
        return cpu->bank->bytes[S_RES_ROOM][room] + cpu->room_entry_offset[room];
    }
    return cpu->bank->bytes[S_RES_SCRIPT][cpu->env.active_script] + 4;
}

const char *scumm_script_hash(ScummCPU *cpu, unsigned id)
{
    if (cpu->env.full_mode) {
        const ScummCodeView *view = scumm_view_get(&cpu->full_registry, scumm_full_script_view(cpu, id));
        return view->body_sha256;
    }
    if (!cpu->script_hash[id][0]) {
        unsigned kind = id >= 256 ? S_RES_ROOM : S_RES_SCRIPT;
        unsigned index = id >= 256 ? id - 256 : id;
        size_t offset = id >= 256 ? cpu->room_entry_offset[index] : 4;
        size_t size = cpu->runtime.resources[kind][index].size - offset;
        g_autofree char *hash = g_compute_checksum_for_data(
            G_CHECKSUM_SHA256, cpu->bank->bytes[kind][index] + offset, size);
        g_strlcpy(cpu->script_hash[id], hash, sizeof(cpu->script_hash[id]));
    }
    return cpu->script_hash[id];
}

static bool select_slot(ScummCPU *cpu, unsigned slot)
{
    ScummSchedSlot *selected = &cpu->scheduler->slots[slot];
    uint32_t full_id=0;
    if(cpu->env.full_mode){
        full_id=selected->scope==SCUMM_SCOPE_ROOM?room_slot_view_get(cpu->full_room_slots,SCUMM_SCHED_MAX_SLOTS,cpu->scheduler,&cpu->full_registry,&cpu->full.resource_runtime,slot):scumm_full_script_view(cpu,selected->script_id);
        if(!full_id||!scumm_view_get(&cpu->full_registry,full_id)){cpu->full.room_exec_blocked=1;cpu->env.state.status=S_BLOCKED;return false;}
    }
    cpu->active_slot = slot;
    cpu->env.active_script = selected->script_id;
    cpu->env.state.pc = selected->pc;
    cpu->env.state.status = S_RUNNING;
    if (cpu->env.full_mode) {
        uint32_t id = full_id;
        const ScummCodeView *view = scumm_view_get(&cpu->full_registry, id);
        cpu->env.view_id = cpu->full.view_id = id;
        cpu->full.active_slot = slot;
        cpu->full.active_generation = selected->starts;
        cpu->env.full_fetch_base = view->resource->guest_base + view->body_offset;
        cpu->env.code_size = view->body_size;
        g_strlcpy(cpu->sha256, view->body_sha256, sizeof(cpu->sha256));
        return true;
    }
    if (selected->script_id >= 256) {
        unsigned room = selected->script_id - 256;
        cpu->env.code_size = cpu->runtime.resources[S_RES_ROOM][room].size - cpu->room_entry_offset[room];
    } else {
        cpu->env.code_size = cpu->runtime.resources[S_RES_SCRIPT][selected->script_id].size - 4;
    }
    g_strlcpy(cpu->sha256, scumm_script_hash(cpu, selected->script_id), sizeof(cpu->sha256));
    return true;
}

void scumm_multi_reset(ScummCPU *cpu)
{
    if (cpu->room.enabled) scumm_room_reset(cpu);
    scumm_sched_root_init(cpu->scheduler, cpu->env.full_mode ? cpu->full.root_script_id : cpu->runtime.script_id);
    if (cpu->env.full_mode && cpu->full.resource_context_enabled &&
        cpu->full.root_resource_alias_index >= 0) {
        cpu->full.resource_entries[cpu->full.root_resource_alias_index].resident = 1;
    }
    cpu->full.start_prepared = false;
    cpu->full.lifecycle_prepared = false;
    cpu->full.delay_prepared = false;
    cpu->scheduler->slot_capacity = SCUMM_SCHED_MAX_SLOTS;
    cpu->nested_depth = 0;
    cpu->scan_index = 0;
    cpu->start_pending = false;
    cpu->root_pass_active = false;
    g_assert(select_slot(cpu, 1));
    cpu->env.state.status = S_READY;
}

bool scumm_multi_pass(ScummCPU *cpu)
{
    if (cpu->root_pass_active || cpu->scheduler->cycle == UINT64_MAX ||
        cpu->env.state.status == S_FAULT || cpu->env.state.status == S_BLOCKED) {
        return false;
    }
    for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
        if (cpu->scheduler->slots[slot].status == SCUMM_SLOT_RUNNABLE) {
            if(!select_slot(cpu,slot))return false;
            ++cpu->scheduler->cycle;
            cpu->scan_index = slot;
            cpu->nested_depth = 0;
            cpu->root_pass_active = true;
            cpu->env.run_retired = 0;
            return true;
        }
    }
    return false;
}

static bool other_live(const ScummCPU *cpu)
{
    for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
        if (slot != cpu->active_slot && cpu->scheduler->slots[slot].status == SCUMM_SLOT_RUNNABLE) {
            return true;
        }
    }
    return false;
}

static bool block(ScummCPU *cpu, const ScummInsn *insn, unsigned reason)
{
    cpu->runtime.blocked_reason = reason;
    cpu->env.state.status = S_BLOCKED;
    cpu->env.state.fault_opcode = insn->opcode;
    return false;
}

bool scumm_multi_prepare(ScummCPU *cpu)
{
    ScummInsn insn;
    ScummState *state = &cpu->env.state;
    if (cpu->env.full_mode) {
        int32_t value;
        if (!scumm_full_decode(cpu->env.version, cpu->env.dialect, scumm_active_code(cpu),
                               cpu->env.code_size, state->pc, &cpu->full, &insn)) return true;
        bool query=insn.handler_id==SCUMM_HANDLER_O5_ISSCRIPTRUNNING;
        if (insn.op!=S_START_SCRIPT && insn.op!=S_STOP_SCRIPT && insn.op!=S_CHAIN_SCRIPT && !query) return true;
        unsigned argument=query?1:0;
        if (!scumm_full_resolve(cpu->env.version, &cpu->full, &insn.arg[argument], &value)) return true;
        if(query){
            cpu->full.script_running=false;
            for(unsigned slot=1;slot<cpu->scheduler->slot_capacity;slot++){
                ScummSchedSlot *entry=&cpu->scheduler->slots[slot];
                if((entry->status==SCUMM_SLOT_RUNNABLE || entry->status==SCUMM_SLOT_WAITING) &&
                   value>=0 && value<=UINT16_MAX && entry->script_id==value){cpu->full.script_running=true;break;}
            }
            cpu->full.lifecycle_prepared=true;cpu->full.lifecycle_action=3;return true;
        }
        if(insn.op==S_STOP_SCRIPT){
            cpu->full.lifecycle_prepared=true;cpu->full.lifecycle_action=1;cpu->full.lifecycle_target=value;return true;
        }
        if (value < 0 || value > UINT16_MAX || (value && !scumm_full_script_view(cpu, value)))
            return block(cpu, &insn, S_BLOCK_RESOURCE_MISSING);
        if (value && cpu->full.resource_context_enabled) {
            int32_t alias = value == cpu->full.root_script_id ? cpu->full.root_resource_alias_index : -1;
            for (uint32_t n = 0; n < cpu->full.resource_count; ++n) {
                if (cpu->full.resources[n].source.id == value)
                    alias = cpu->full.resources[n].resource_alias_index;
            }
            if (alias < 0) {
                cpu->full.resource_status = FULL_RESOURCE_CATALOG_CONTEXT_MISSING;
                return block(cpu, &insn, S_BLOCK_RESOURCE_MISSING);
            }
        }
        bool chain=insn.op==S_CHAIN_SCRIPT;
        if (value) {
            if (!chain && cpu->nested_depth == SCUMM_SCHED_MAX_CALL_DEPTH)
                return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
            bool found = false;
            for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
                ScummSchedSlot *entry = &cpu->scheduler->slots[slot];
                if (((entry->status == SCUMM_SLOT_FREE || entry->status == SCUMM_SLOT_STOPPED) ||
                     entry->script_id == value || (chain && slot==cpu->active_slot)) && entry->starts != UINT64_MAX) {
                    cpu->pending_slot = slot;found = true;break;
                }
            }
            if (!found) return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
        }
        cpu->pending_script = value;
        if(chain){cpu->full.lifecycle_prepared=true;cpu->full.lifecycle_action=2;cpu->full.lifecycle_target=value;}
        else cpu->start_pending = cpu->full.start_prepared = true;
        return true;
    }
    if (!scumm_decode(2, scumm_active_code(cpu), cpu->env.code_size, state->pc, &insn)) {
        return true;
    }
    if ((insn.op == S_ACTOR_CONFIG && insn.subop == 3 &&
         cpu->env.active_script != cpu->runtime.script_id) ||
        (insn.op == S_VERB && insn.payload_size &&
         cpu->env.active_script != cpu->runtime.script_id) ||
        ((insn.op == S_CUTSCENE || insn.op == S_CURSOR) && other_live(cpu))) {
        return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
    }
    if (insn.op == S_LOAD_ROOM && cpu->room.enabled) {
        uint16_t target;
        if (!scumm_resolve_value(2, state, &insn.arg[0], &target)) return true;
        return scumm_room_prepare(cpu, &insn, target);
    }
    bool transition_call = cpu->room.phase == ROOM_ENTRY || cpu->room.phase == ROOM_GLOBAL5;
    if (transition_call && !cpu->objects_enabled && insn.op == S_START_SCRIPT)
        return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
    if (insn.op != S_START_SCRIPT) {
        return true;
    }
    uint16_t id;
    /* Let the shared interpreter report the canonical bad-variable fault. */
    if (!scumm_resolve_value(2, state, &insn.arg[0], &id)) {
        return true;
    }
    /* Replacing any live transition ancestor would invalidate its phase owner.
     * Keep the request atomic until that lifecycle is supported. */
    if (transition_call && id) {
        ScummSchedSlot *active = &cpu->scheduler->slots[cpu->active_slot];
        if (active->scope == SCUMM_SCOPE_GLOBAL && active->script_id == id)
            return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
        for (unsigned depth = 0; depth < cpu->nested_depth; ++depth) {
            ScummSchedSlot *ancestor = &cpu->scheduler->slots[cpu->nested[depth].slot];
            if (ancestor->status == SCUMM_SLOT_RUNNABLE &&
                ancestor->starts == cpu->nested[depth].generation &&
                ancestor->scope == SCUMM_SCOPE_GLOBAL && ancestor->script_id == id)
                return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
        }
    }
    if (id && (id >= SCUMM_RESOURCE_SLOTS || id >= cpu->runtime.counts[S_RES_SCRIPT] ||
               !cpu->runtime.resources[S_RES_SCRIPT][id].available)) {
        return block(cpu, &insn, S_BLOCK_RESOURCE_MISSING);
    }
    if (id) {
        if (cpu->nested_depth == SCUMM_SCHED_MAX_CALL_DEPTH) {
            return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
        }
        bool free_slot = false;
        for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
            ScummSchedSlot *entry = &cpu->scheduler->slots[slot];
            if ((entry->status != SCUMM_SLOT_RUNNABLE || entry->script_id == id) &&
                entry->starts != UINT64_MAX) {
                free_slot = true;
                cpu->pending_slot = slot;
                break;
            }
        }
        if (!free_slot) {
            return block(cpu, &insn, S_BLOCK_UNIMPLEMENTED);
        }
    }
    cpu->pending_script = id;
    cpu->start_pending = true;
    return true;
}

/* Preflight reserves capacity; launch without recursively entering TCG. */
static unsigned room_free_slot(ScummCPU *cpu)
{
    for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot)
        if (cpu->scheduler->slots[slot].status != SCUMM_SLOT_RUNNABLE &&
            cpu->scheduler->slots[slot].starts != UINT64_MAX) return slot;
    return 0;
}

static void room_launch(ScummCPU *cpu, unsigned id, unsigned scope)
{
    unsigned slot = room_free_slot(cpu);
    g_assert(slot);
    ScummSchedSlot *entry = &cpu->scheduler->slots[slot];
    uint64_t generation = entry->starts + 1;
    memset(entry, 0, sizeof(*entry));
    entry->starts = generation;
    entry->status = SCUMM_SLOT_RUNNABLE;
    entry->scope = scope;
    entry->script_id = id;
    if (scope == SCUMM_SCOPE_ROOM) {
        cpu->room.entry_slot = slot;
        cpu->room.entry_generation = generation;
        cpu->room.entry_called = true;
    } else {
        cpu->room.global_slot = slot;
        cpu->room.global_generation = generation;
        cpu->room.global5_called = true;
        cpu->runtime.resources[S_RES_SCRIPT][5].resident = 1;
    }
    g_assert(select_slot(cpu, slot));
}

static void room_launch_global5(ScummCPU *cpu)
{
    for (unsigned slot = 1; slot < cpu->scheduler->slot_capacity; ++slot) {
        ScummSchedSlot *entry = &cpu->scheduler->slots[slot];
        if (entry->status == SCUMM_SLOT_RUNNABLE && entry->scope == SCUMM_SCOPE_GLOBAL &&
            entry->script_id == 5) entry->status = SCUMM_SLOT_STOPPED;
    }
    cpu->room.phase = ROOM_GLOBAL5;
    room_launch(cpu, 5, SCUMM_SCOPE_GLOBAL);
}

/* Called only after the current instruction's observations have committed. */
void scumm_multi_after_step(ScummCPU *cpu)
{
    ScummScheduler *scheduler = cpu->scheduler;
    ScummSchedSlot *active = &scheduler->slots[cpu->active_slot];
    ScummState *state = &cpu->env.state;
    active->pc = state->pc;
    active->retired = state->retired;
    if(cpu->env.full_mode && cpu->full.delay_prepared){
        active->delay=cpu->full.prepared_delay;active->status=SCUMM_SLOT_WAITING;cpu->full.delay_prepared=false;
    }
    if (cpu->room.request_pending) {
        cpu->room.request_pending = false;
        cpu->nested[cpu->nested_depth].slot = cpu->active_slot;
        cpu->nested[cpu->nested_depth++].generation = active->starts;
        if (cpu->objects_enabled) scumm_room_commit_objects(cpu);
        cpu->runtime.current_room = cpu->room.target;
        cpu->runtime.resources[S_RES_ROOM][cpu->room.target].resident = 1;
        state->vars[4] = cpu->room.target;
        state->vars[36] = cpu->room.target;
        /* Amiga v2 uses a 320-pixel viewport for scalar camera bounds. */
        state->vars[23] = 160;
        state->vars[24] = (uint16_t)(cpu->room.width - 160);
        cpu->room.setup = true;
        cpu->room.published = true;
        if (cpu->objects_enabled) cpu->room.actors_initialized = true;
        if (cpu->room.entry_size) {
            cpu->room.phase = ROOM_ENTRY;
            room_launch(cpu, 256u + cpu->room.target, SCUMM_SCOPE_ROOM);
        } else {
            room_launch_global5(cpu);
        }
        return;
    }
    if ((state->status == S_WAIT || state->status == S_RETURN) &&
        cpu->room.phase == ROOM_ENTRY && cpu->active_slot == cpu->room.entry_slot &&
        active->starts == cpu->room.entry_generation) {
        if (state->status == S_RETURN) active->status = SCUMM_SLOT_STOPPED;
        room_launch_global5(cpu);
        return;
    }
    if ((state->status == S_WAIT || state->status == S_RETURN) &&
        cpu->room.phase == ROOM_GLOBAL5 && cpu->active_slot == cpu->room.global_slot &&
        active->starts == cpu->room.global_generation) {
        cpu->room.phase = ROOM_COMPLETE;
        cpu->room.complete = true;
    }
    if (cpu->env.full_mode && cpu->full.lifecycle_prepared) {
        unsigned action=cpu->full.lifecycle_action;
        int32_t target=cpu->full.lifecycle_target;
        cpu->full.lifecycle_prepared=false;
        if(action==1){
            if(!target)target=active->script_id;
            bool stopped_current=false;
            for(unsigned slot=1;slot<scheduler->slot_capacity;slot++){
                ScummSchedSlot *entry=&scheduler->slots[slot];
                if((entry->status==SCUMM_SLOT_RUNNABLE || entry->status==SCUMM_SLOT_WAITING) &&
                   target>=0 && target<=UINT16_MAX && entry->script_id==target){
                    entry->status=SCUMM_SLOT_STOPPED;if(slot==cpu->active_slot)stopped_current=true;
                }
            }
            if(stopped_current)state->status=S_RETURN;
            cpu->full.lifecycle_action=0;
        }else if(action==2){
            active->status=SCUMM_SLOT_STOPPED;
            if(target){cpu->start_pending=true;}else{state->status=S_RETURN;cpu->full.lifecycle_action=0;}
        }else cpu->full.lifecycle_action=0;
    }
    if (cpu->start_pending) {
        unsigned id = cpu->pending_script;
        cpu->start_pending = false;
        cpu->full.start_prepared = false;
        if (!id) {
            return;
        }
        unsigned caller = cpu->active_slot;
        uint64_t caller_generation = active->starts;
        for (unsigned slot = 1; slot < scheduler->slot_capacity; ++slot) {
            ScummSchedSlot *existing = &scheduler->slots[slot];
            if ((existing->status == SCUMM_SLOT_RUNNABLE ||
                 (cpu->env.full_mode && existing->status == SCUMM_SLOT_WAITING)) &&
                existing->script_id == id) {
                existing->status = SCUMM_SLOT_STOPPED;
            }
        }
        unsigned slot = cpu->pending_slot;
        ScummSchedSlot *child = &scheduler->slots[slot];
        uint64_t generation = child->starts + 1;
        memset(child, 0, sizeof(*child));
        child->starts = generation;
        child->status = SCUMM_SLOT_RUNNABLE;
        child->scope = SCUMM_SCOPE_GLOBAL;
        child->script_id = id;
        if (!(cpu->env.full_mode && cpu->full.lifecycle_action==2)) {
            cpu->nested[cpu->nested_depth].slot = caller;
            cpu->nested[cpu->nested_depth++].generation = caller_generation;
        }
        cpu->full.lifecycle_action=0;
        if (cpu->env.full_mode) {
            if (cpu->full.resource_context_enabled && id == cpu->full.root_script_id && cpu->full.root_resource_alias_index >= 0)
                cpu->full.resource_entries[cpu->full.root_resource_alias_index].resident = 1;
            for (uint32_t n = 0; n < cpu->full.resource_count; ++n) {
                ScummFullResource *resource = &cpu->full.resources[n];
                if (resource->source.id != id) continue;
                resource->resident = true;
                if (resource->resource_alias_index >= 0)
                    cpu->full.resource_entries[resource->resource_alias_index].resident = 1;
            }
        } else {
            cpu->runtime.resources[S_RES_SCRIPT][id].resident = 1;
        }
        (void)select_slot(cpu, slot);
        return;
    }
    if (state->status != S_WAIT && state->status != S_RETURN) {
        return;
    }
    if (state->status == S_RETURN) {
        active->status = SCUMM_SLOT_STOPPED;
    }
    while (cpu->nested_depth) {
        --cpu->nested_depth;
        unsigned parent = cpu->nested[cpu->nested_depth].slot;
        ScummSchedSlot *entry = &scheduler->slots[parent];
        if (entry->status == SCUMM_SLOT_RUNNABLE &&
            entry->starts == cpu->nested[cpu->nested_depth].generation) {
            (void)select_slot(cpu, parent);
            return;
        }
    }
    for (unsigned slot = cpu->scan_index + 1; slot < scheduler->slot_capacity; ++slot) {
        if (scheduler->slots[slot].status == SCUMM_SLOT_RUNNABLE) {
            cpu->scan_index = slot;
            (void)select_slot(cpu, slot);
            return;
        }
    }
    cpu->root_pass_active = false;
}
