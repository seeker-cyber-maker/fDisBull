/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_resource_runtime.h"
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

typedef struct JsonWriter {
    char *buffer;
    size_t capacity, length;
} JsonWriter;

static bool appendf(JsonWriter *w, const char *format, ...) {
    va_list ap;
    int n;
    size_t available = w->length < w->capacity ? w->capacity - w->length : 0;
    va_start(ap, format);
    n = vsnprintf(available ? w->buffer + w->length : NULL, available, format, ap);
    va_end(ap);
    if (n < 0)
        return false;
    if ((size_t)n >= available) {
        w->length += (size_t)n;
        return false;
    }
    w->length += (size_t)n;
    return true;
}

static bool is_hex(const char *s) {
    size_t i;
    if (!s || strlen(s) != 64)
        return false;
    for (i=0;i<64;i++)
        if (!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))
            return false;
    return true;
}

static int hex_nibble(char c) {
    if (c>='0'&&c<='9') return c-'0';
    if (c>='a'&&c<='f') return c-'a'+10;
    return -1;
}

static bool decode_sha(const char *s, uint8_t out[32]) {
    unsigned i;
    if (!is_hex(s)) return false;
    for (i=0;i<32;i++)
        out[i]=(uint8_t)((hex_nibble(s[2*i])<<4)|hex_nibble(s[2*i+1]));
    return true;
}

static void encode_sha(const uint8_t in[32], char out[65]) {
    static const char hex[]="0123456789abcdef";
    unsigned i;
    for (i=0;i<32;i++) { out[2*i]=hex[in[i]>>4]; out[2*i+1]=hex[in[i]&15]; }
    out[64]='\0';
}

bool full_resource_kind_from_scumm(uint32_t scumm_type, uint32_t *kind) {
    if (!kind) return false;
    switch (scumm_type) {
    case FULL_RESOURCE_SCUMM_COSTUME: *kind=FULL_RESOURCE_COSTUME; return true;
    case FULL_RESOURCE_SCUMM_ROOM: *kind=FULL_RESOURCE_ROOM; return true;
    case FULL_RESOURCE_SCUMM_SCRIPT: *kind=FULL_RESOURCE_SCRIPT; return true;
    case FULL_RESOURCE_SCUMM_SOUND: *kind=FULL_RESOURCE_SOUND; return true;
    default: return false;
    }
}

bool full_resource_scumm_from_kind(uint32_t kind, uint32_t *scumm_type) {
    if (!scumm_type) return false;
    switch (kind) {
    case FULL_RESOURCE_COSTUME: *scumm_type=FULL_RESOURCE_SCUMM_COSTUME; return true;
    case FULL_RESOURCE_ROOM: *scumm_type=FULL_RESOURCE_SCUMM_ROOM; return true;
    case FULL_RESOURCE_SCRIPT: *scumm_type=FULL_RESOURCE_SCUMM_SCRIPT; return true;
    case FULL_RESOURCE_SOUND: *scumm_type=FULL_RESOURCE_SCUMM_SOUND; return true;
    default: return false;
    }
}

static int same_source(const FullResourceEntry *a, const FullResourceEntry *b) {
    return a->kind==b->kind && a->id==b->id &&
           a->identity.view_id==b->identity.view_id &&
           a->identity.generation==b->identity.generation &&
           memcmp(a->identity.sha256,b->identity.sha256,32)==0 &&
           a->backing==b->backing && a->bytes==b->bytes && a->size==b->size &&
           a->initial_resident==b->initial_resident && a->initial_locked==b->initial_locked;
}

static bool runtime_bound(const FullResourceRuntime *runtime) {
    uint8_t manifest_hash[32];size_t i;
    if (!runtime||!runtime->initialized||runtime->catalog.reset_epoch!=runtime->reset_epoch||
        runtime->catalog.entry_count>FULL_RESOURCE_RUNTIME_MAX_ROWS||
        runtime->catalog.entry_count>runtime->initial_capacity||
        !runtime->catalog.entries||!runtime->initial_entries||
        runtime->version>2||runtime->dialect>FULL_RESOURCE_C64||
        !is_hex(runtime->manifest_sha256)||!is_hex(runtime->catalog_sha256)||
        strcmp(runtime->manifest_sha256,runtime->catalog_sha256)||
        memcmp(runtime->catalog.resource_count,runtime->initial_resource_count,sizeof(runtime->initial_resource_count))||
        memcmp(runtime->catalog.bounds_known,runtime->initial_bounds_known,sizeof(runtime->initial_bounds_known))||
        memcmp(runtime->catalog.entries_complete,runtime->initial_entries_complete,sizeof(runtime->initial_entries_complete))||
        !decode_sha(runtime->manifest_sha256,manifest_hash)||
        memcmp(runtime->catalog.manifest_sha256,manifest_hash,32))
        return false;
    for (i=0;i<runtime->catalog.entry_count;i++) {
        const FullResourceEntry *e=&runtime->catalog.entries[i];
        if (!same_source(e,&runtime->initial_entries[i])||e->resident>1||e->locked>1)
            return false;
    }
    return true;
}

static bool copy_source_row(const FullResourceSourceRow *row,
                            FullResourceVerifyBytes verify, void *opaque,
                            FullResourceEntry *out) {
    uint32_t kind;
    if (!row || !full_resource_kind_from_scumm(row->scumm_type,&kind) ||
        row->id>0xffff || row->initial_resident>1 || row->initial_locked>1 ||
        row->backing>FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE)
        return false;
    memset(out,0,sizeof(*out));
    out->kind=kind; out->id=(int32_t)row->id; out->backing=row->backing;
    out->resident=row->initial_resident; out->locked=row->initial_locked;
    out->initial_resident=row->initial_resident; out->initial_locked=row->initial_locked;
    out->bytes=row->bytes; out->size=row->size;
    out->identity.view_id=row->view_id; out->identity.generation=row->view_generation;
    if (row->backing==FULL_RESOURCE_BACKING_AVAILABLE) {
        if (!row->bytes || !row->size || !row->view_id || !verify ||
            !decode_sha(row->sha256,out->identity.sha256) ||
            !verify(row->bytes,row->size,row->sha256,opaque))
            return false;
    } else if (row->backing==FULL_RESOURCE_BACKING_NO_OFFSET) {
        if (row->bytes || row->size || row->view_id ||
            (row->sha256 && row->sha256[0]))
            return false;
    } else {
        if (row->bytes || !row->size || row->view_id ||
            !decode_sha(row->sha256,out->identity.sha256))
            return false;
    }
    return true;
}

enum FullResourceStatus full_resource_runtime_init(
    FullResourceRuntime *runtime, const FullResourceManifest *manifest,
    const FullResourceSourceRow *rows, size_t row_count,
    FullResourceEntry *entry_storage, size_t entry_capacity,
    FullResourceEntry *initial_storage, size_t initial_capacity,
    FullResourceVerifyBytes verify_bytes,
    FullResourceVerifyCatalogRow verify_catalog_row, void *verify_opaque) {
    FullResourceEntry staged[FULL_RESOURCE_RUNTIME_MAX_ROWS];
    uint8_t manifest_digest[32];
    size_t i,j;
    uintptr_t eb,ib,ee,ie;size_t storage_bytes;
    if (!runtime || !manifest || (!rows&&row_count) || !entry_storage ||
        !initial_storage || row_count>FULL_RESOURCE_RUNTIME_MAX_ROWS ||
        row_count>entry_capacity || row_count>initial_capacity)
        return FULL_RESOURCE_CAPACITY;
    if (!verify_catalog_row)
        return FULL_RESOURCE_BAD_IDENTITY;
    storage_bytes=row_count*sizeof(*entry_storage);eb=(uintptr_t)entry_storage;ib=(uintptr_t)initial_storage;
    if (storage_bytes && (eb>UINTPTR_MAX-storage_bytes || ib>UINTPTR_MAX-storage_bytes))
        return FULL_RESOURCE_BAD_OPERATION;
    ee=eb+storage_bytes;ie=ib+storage_bytes;
    if (storage_bytes && eb<ie && ib<ee)
        return FULL_RESOURCE_BAD_OPERATION;
    uintptr_t rb=(uintptr_t)runtime,re=rb+sizeof(*runtime);
    if (re<rb || (storage_bytes&&((eb<re&&rb<ee)||(ib<re&&rb<ie))))
        return FULL_RESOURCE_BAD_OPERATION;
    if (manifest->version>2) return FULL_RESOURCE_UNSUPPORTED_VERSION;
    if (manifest->dialect>FULL_RESOURCE_C64) return FULL_RESOURCE_BAD_DIALECT;
    if (!manifest->reset_epoch || !manifest->manifest_sha256 ||
        !manifest->expected_manifest_sha256 || !manifest->catalog_sha256 ||
        strcmp(manifest->manifest_sha256,manifest->expected_manifest_sha256) ||
        !decode_sha(manifest->manifest_sha256,manifest_digest) ||
        !is_hex(manifest->catalog_sha256) ||
        strcmp(manifest->manifest_sha256,manifest->catalog_sha256))
        return FULL_RESOURCE_BAD_IDENTITY;
    for (i=0;i<5;i++)
        if (manifest->bounds_known[i]>1 || manifest->entries_complete[i]>1 ||
            (manifest->entries_complete[i]&&!manifest->bounds_known[i]) ||
            (manifest->bounds_known[i]&&manifest->resource_count[i]>65536))
            return FULL_RESOURCE_BAD_OPERATION;
    for (i=0;i<row_count;i++) {
        if (rows[i].version!=manifest->version || rows[i].dialect!=manifest->dialect ||
            !verify_catalog_row(manifest,&rows[i],verify_opaque))
            return FULL_RESOURCE_BAD_IDENTITY;
        if (!copy_source_row(&rows[i],verify_bytes,verify_opaque,&staged[i]))
            return FULL_RESOURCE_BAD_IDENTITY;
        if (staged[i].identity.view_id>UINT32_MAX)
            return FULL_RESOURCE_BAD_IDENTITY;
        if (manifest->bounds_known[staged[i].kind] &&
            (uint32_t)staged[i].id>=manifest->resource_count[staged[i].kind])
            return FULL_RESOURCE_BAD_ID;
        for (j=0;j<i;j++) {
            if (staged[j].kind==staged[i].kind && staged[j].id==staged[i].id)
                return FULL_RESOURCE_AMBIGUOUS_CATALOG;
            if (staged[j].identity.view_id &&
                staged[j].identity.view_id==staged[i].identity.view_id)
                return FULL_RESOURCE_AMBIGUOUS_CATALOG;
        }
    }
    for (i=1;i<5;i++) {
        if (manifest->entries_complete[i]) {
            uint32_t id;
            if (manifest->resource_count[i]>row_count)
                return FULL_RESOURCE_CAPACITY;
            for (id=0;id<manifest->resource_count[i];id++) {
                bool found=false;
                for (j=0;j<row_count;j++)
                    if (staged[j].kind==i && staged[j].id==(int32_t)id) { found=true; break; }
                if (!found) return FULL_RESOURCE_CATALOG_INCONSISTENT;
            }
        }
    }
    for (i=0;i<row_count;i++) {
        entry_storage[i]=staged[i];
        initial_storage[i]=staged[i];
    }
    memset(runtime,0,sizeof(*runtime));
    runtime->catalog.entries=entry_storage;
    runtime->catalog.entry_count=row_count;
    memcpy(runtime->catalog.resource_count,manifest->resource_count,sizeof(manifest->resource_count));
    memcpy(runtime->catalog.bounds_known,manifest->bounds_known,sizeof(manifest->bounds_known));
    memcpy(runtime->catalog.entries_complete,manifest->entries_complete,sizeof(manifest->entries_complete));
    runtime->catalog.reset_epoch=manifest->reset_epoch;
    memcpy(runtime->catalog.manifest_sha256,manifest_digest,32);
    runtime->initial_entries=initial_storage;
    runtime->initial_capacity=initial_capacity;
    runtime->version=manifest->version; runtime->dialect=manifest->dialect;
    memcpy(runtime->initial_resource_count,manifest->resource_count,sizeof(manifest->resource_count));
    memcpy(runtime->initial_bounds_known,manifest->bounds_known,sizeof(manifest->bounds_known));
    memcpy(runtime->initial_entries_complete,manifest->entries_complete,sizeof(manifest->entries_complete));
    runtime->reset_epoch=manifest->reset_epoch;
    memcpy(runtime->manifest_sha256,manifest->manifest_sha256,65);
    memcpy(runtime->catalog_sha256,manifest->catalog_sha256,65);
    runtime->initialized=true;
    return FULL_RESOURCE_OK;
}

enum FullResourceStatus full_resource_runtime_reset(
    FullResourceRuntime *runtime, uint64_t new_epoch,
    FullResourceResetDelta *deltas, size_t delta_capacity,
    size_t *delta_count) {
    size_t i,required=0,n=0;
    if (delta_count) *delta_count=0;
    if (!runtime || !runtime->initialized || !delta_count)
        return FULL_RESOURCE_BAD_OPERATION;
    if (!runtime_bound(runtime))
        return FULL_RESOURCE_BAD_IDENTITY;
    if (new_epoch<=runtime->reset_epoch)
        return FULL_RESOURCE_BAD_IDENTITY;
    for (i=0;i<runtime->catalog.entry_count;i++) {
        FullResourceEntry *now=&runtime->catalog.entries[i];
        const FullResourceEntry *initial=&runtime->initial_entries[i];
        if (!same_source(now,initial)) return FULL_RESOURCE_BAD_IDENTITY;
        required += now->resident!=initial->resident;
        required += now->locked!=initial->locked;
    }
    if (required>delta_capacity || (required&&!deltas))
        return FULL_RESOURCE_CAPACITY;
    for (i=0;i<runtime->catalog.entry_count;i++) {
        FullResourceEntry *now=&runtime->catalog.entries[i];
        const FullResourceEntry *initial=&runtime->initial_entries[i];
        if (now->resident!=initial->resident)
            deltas[n++]=(FullResourceResetDelta){now->kind,now->id,FULL_RESOURCE_DELTA_RESIDENT,
              now->resident,initial->resident,now->identity};
        if (now->locked!=initial->locked)
            deltas[n++]=(FullResourceResetDelta){now->kind,now->id,FULL_RESOURCE_DELTA_LOCKED,
              now->locked,initial->locked,now->identity};
    }
    for (i=0;i<runtime->catalog.entry_count;i++) {
        runtime->catalog.entries[i].resident=runtime->initial_entries[i].resident;
        runtime->catalog.entries[i].locked=runtime->initial_entries[i].locked;
    }
    runtime->reset_epoch=new_epoch;
    runtime->catalog.reset_epoch=new_epoch;
    *delta_count=n;
    return FULL_RESOURCE_OK;
}

static bool handler_operation(unsigned version, uint16_t handler,
                              uint8_t *operation, uint32_t *kind) {
    if (version==0) {
        switch (handler) {
        case FULL_RESOURCE_H_LOAD_COSTUME: *operation=FULL_RESOURCE_OP_LOAD; *kind=FULL_RESOURCE_COSTUME; return true;
        case FULL_RESOURCE_H_LOAD_ROOM: *operation=FULL_RESOURCE_OP_LOAD; *kind=FULL_RESOURCE_ROOM; return true;
        case FULL_RESOURCE_H_LOAD_SCRIPT: *operation=FULL_RESOURCE_OP_LOAD; *kind=FULL_RESOURCE_SCRIPT; return true;
        case FULL_RESOURCE_H_LOAD_SOUND: *operation=FULL_RESOURCE_OP_LOAD; *kind=FULL_RESOURCE_SOUND; return true;
        case FULL_RESOURCE_H_LOCK_COSTUME: *operation=FULL_RESOURCE_OP_LOCK; *kind=FULL_RESOURCE_COSTUME; return true;
        case FULL_RESOURCE_H_LOCK_ROOM: *operation=FULL_RESOURCE_OP_LOCK; *kind=FULL_RESOURCE_ROOM; return true;
        case FULL_RESOURCE_H_LOCK_SCRIPT: *operation=FULL_RESOURCE_OP_LOCK; *kind=FULL_RESOURCE_SCRIPT; return true;
        case FULL_RESOURCE_H_LOCK_SOUND: *operation=FULL_RESOURCE_OP_LOCK; *kind=FULL_RESOURCE_SOUND; return true;
        case FULL_RESOURCE_H_UNLOCK_COSTUME: *operation=FULL_RESOURCE_OP_UNLOCK; *kind=FULL_RESOURCE_COSTUME; return true;
        case FULL_RESOURCE_H_UNLOCK_ROOM: *operation=FULL_RESOURCE_OP_UNLOCK; *kind=FULL_RESOURCE_ROOM; return true;
        case FULL_RESOURCE_H_UNLOCK_SCRIPT: *operation=FULL_RESOURCE_OP_UNLOCK; *kind=FULL_RESOURCE_SCRIPT; return true;
        case FULL_RESOURCE_H_UNLOCK_SOUND: *operation=FULL_RESOURCE_OP_UNLOCK; *kind=FULL_RESOURCE_SOUND; return true;
        default: return false;
        }
    }
    if ((version==1||version==2) && handler==FULL_RESOURCE_H_O2_ROUTINES) {
        *operation=FULL_RESOURCE_OP_ROUTINE; *kind=FULL_RESOURCE_INVALID; return true;
    }
    return false;
}

static FullResourceEntry *lookup_entry(FullResourceRuntime *runtime,
                                       uint32_t kind, int32_t id) {
    size_t i;
    int32_t effective=(uint16_t)id;
    for (i=0;i<runtime->catalog.entry_count;i++)
        if (runtime->catalog.entries[i].kind==kind &&
            runtime->catalog.entries[i].id==effective)
            return &runtime->catalog.entries[i];
    return NULL;
}

enum FullResourceStatus full_resource_runtime_dispatch(
    FullResourceRuntime *runtime, const FullResourceCallsite *callsite,
    FullResourceHandlerLookup handler_lookup, void *lookup_opaque,
    FullResourceValidateInstruction validate_instruction, void *instruction_opaque,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    FullResourceEvent *event) {
    FullResourceRequest request;
    FullResourceResult result;
    FullResourceEntry *target=NULL;
    uint32_t kind; uint8_t operation; uint16_t actual_handler;
    uint32_t scumm_kind=UINT32_MAX;
    char target_hash[FULL_RESOURCE_SHA256_HEX];
    enum FullResourceStatus status;
    size_t i;
    if (!event) return FULL_RESOURCE_BAD_OPERATION;
    memset(event,0,sizeof(*event));
    if (!runtime || !runtime->initialized || !callsite || !handler_lookup ||
        !validate_instruction ||
        !verify_bytes || !callsite->code_bytes || !callsite->code_size ||
        !callsite->active_view_id || !callsite->slot_generation_known ||
        (callsite->active_script_present&&!callsite->active_script_known) ||
        !callsite->code_sha256 || !is_hex(callsite->code_sha256) ||
        callsite->pc>=callsite->code_size || callsite->next_pc<=callsite->pc ||
        callsite->next_pc>callsite->code_size)
        return FULL_RESOURCE_BAD_OPERATION;
    if (!runtime_bound(runtime))
        return FULL_RESOURCE_BAD_IDENTITY;
    if (callsite->version!=runtime->version || callsite->dialect!=runtime->dialect)
        return FULL_RESOURCE_BAD_DIALECT;
    if (callsite->reset_epoch!=runtime->reset_epoch || !callsite->catalog_sha256 ||
        strcmp(callsite->catalog_sha256,runtime->catalog_sha256))
        return FULL_RESOURCE_BAD_IDENTITY;
    if (!verify_bytes(callsite->code_bytes,callsite->code_size,callsite->code_sha256,verify_opaque))
        return FULL_RESOURCE_BAD_IDENTITY;
    actual_handler=handler_lookup(callsite->version,callsite->opcode,lookup_opaque);
    if (!actual_handler || actual_handler!=callsite->handler_id ||
        !handler_operation(callsite->version,callsite->handler_id,&operation,&kind))
        return FULL_RESOURCE_BAD_OPERATION;
    if (!validate_instruction(callsite,instruction_opaque))
        return FULL_RESOURCE_BAD_IDENTITY;
    if (callsite->version==2 && callsite->game_is_maniac &&
        operation==FULL_RESOURCE_OP_ROUTINE && (callsite->subop&15)!=0 &&
        (callsite->subop>>4)==6 && callsite->resolved_id==1 &&
        !callsite->active_script_known)
        return FULL_RESOURCE_ACTIVE_SCRIPT_CONTEXT_MISSING;
    memset(&request,0,sizeof(request));
    request.version=callsite->version; request.dialect=callsite->dialect;
    request.op=operation; request.explicit_kind=kind;
    request.resolved_id=callsite->resolved_id; request.subcommand=callsite->subop;
    request.game_is_maniac=callsite->game_is_maniac;
    request.active_script_is_9=callsite->active_script_known && callsite->active_script_present &&
                               callsite->active_script_number==9;
    if (operation!=FULL_RESOURCE_OP_ROUTINE) {
        if (!(operation==FULL_RESOURCE_OP_LOAD &&
              (uint16_t)callsite->resolved_id==0))
            target=lookup_entry(runtime,kind,callsite->resolved_id);
    } else {
        unsigned tc=callsite->subop>>4, low=callsite->subop&15;
        switch (tc) {case 2:kind=FULL_RESOURCE_COSTUME;break;case 3:kind=FULL_RESOURCE_ROOM;break;
                     case 5:kind=FULL_RESOURCE_SCRIPT;break;case 6:kind=FULL_RESOURCE_SOUND;break;default:kind=FULL_RESOURCE_INVALID;break;}
        if (low && kind!=FULL_RESOURCE_INVALID &&
            !(low==1 && (uint16_t)callsite->resolved_id==0) &&
            !(callsite->version==2 && callsite->game_is_maniac &&
              callsite->active_script_known && callsite->active_script_present &&
              callsite->active_script_number==9 &&
              kind==FULL_RESOURCE_SOUND && callsite->resolved_id==1))
            target=lookup_entry(runtime,kind,callsite->resolved_id);
    }
    if (target) {
        for (i=0;i<runtime->catalog.entry_count;i++)
            if (!same_source(&runtime->catalog.entries[i],&runtime->initial_entries[i]))
                return FULL_RESOURCE_BAD_IDENTITY;
        if (target->backing==FULL_RESOURCE_BACKING_AVAILABLE) {
            encode_sha(target->identity.sha256,target_hash);
            if (!verify_bytes(target->bytes,target->size,target_hash,verify_opaque))
                return FULL_RESOURCE_BAD_IDENTITY;
        }
        request.identity_is_bound=1; request.expected_identity=target->identity;
    }
    status=full_resource_apply(&runtime->catalog,&request,&result);
    event->version=callsite->version; event->dialect=callsite->dialect;
    event->status=(uint8_t)status; event->operation=operation;
    event->game_is_maniac=callsite->game_is_maniac;
    event->active_script_context_known=callsite->active_script_known;
    event->active_script_present=callsite->active_script_present;
    event->active_script_number=callsite->active_script_number;
    event->slot_generation_known=callsite->slot_generation_known;
    event->handler_id=callsite->handler_id; event->slot=callsite->slot;
    event->opcode=callsite->opcode; event->subop=callsite->subop;
    event->resolved_id=callsite->resolved_id; event->resource_id=result.id;
    event->resource_kind=result.kind; event->reset_epoch=callsite->reset_epoch;
    event->slot_generation=callsite->slot_generation; event->retired=callsite->retired;
    event->active_view_id=callsite->active_view_id; event->pc=callsite->pc; event->next_pc=callsite->next_pc;
    memcpy(event->code_sha256,callsite->code_sha256,65);
    memcpy(event->manifest_sha256,runtime->manifest_sha256,65);
    memcpy(event->catalog_sha256,runtime->catalog_sha256,65);
    event->resource_identity=result.identity; event->delta_count=result.delta_count;
    memcpy(event->deltas,result.deltas,sizeof(result.deltas));
    if (result.kind>=FULL_RESOURCE_ROOM && result.kind<=FULL_RESOURCE_SOUND &&
        full_resource_scumm_from_kind(result.kind,&scumm_kind)) {
        event->resource_scumm_type=scumm_kind;
        if (target) { event->resource_size=target->size;event->resource_backing=target->backing; }
        for (i=0;i<result.delta_count;i++) {
            uint16_t field=result.deltas[i].field==FULL_RESOURCE_DELTA_RESIDENT?
                FULL_RESOURCE_SCENE_RESIDENT:FULL_RESOURCE_SCENE_LOCKED;
            FullResourceSceneChange *ch=&event->scene_changes[event->scene_change_count++];
            ch->domain=FULL_RESOURCE_SCENE_RESOURCE;ch->field=field;
            ch->resource_id=(uint32_t)result.id;ch->resource_scumm_type=scumm_kind;
            ch->subject=(scumm_kind<<16)|(uint16_t)result.id;
            ch->source_id=(uint32_t)result.identity.view_id;
            ch->source_generation=result.identity.generation;
            encode_sha(result.identity.sha256,ch->source_sha256);
            ch->before=result.deltas[i].before;ch->after=result.deltas[i].after;
        }
    }
    return status;
}

bool full_resource_snapshot_json(const FullResourceRuntime *runtime,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    char *buffer, size_t capacity, size_t *written) {
    JsonWriter w={buffer,capacity,0}; size_t order[FULL_RESOURCE_RUNTIME_MAX_ROWS];
    size_t i,j;
    if (written) *written=0;
    if (!runtime_bound(runtime)||!verify_bytes||!buffer||!capacity||!written||
        runtime->catalog.entry_count>FULL_RESOURCE_RUNTIME_MAX_ROWS) return false;
    for (i=0;i<runtime->catalog.entry_count;i++) {
        const FullResourceEntry *e=&runtime->catalog.entries[i];
        if (!same_source(e,&runtime->initial_entries[i]) || e->resident>1 || e->locked>1)
            return false;
        if (e->backing==FULL_RESOURCE_BACKING_AVAILABLE) {
            char sha[65];encode_sha(e->identity.sha256,sha);
            if (!verify_bytes(e->bytes,e->size,sha,verify_opaque)) return false;
        }
    }
    for (i=0;i<runtime->catalog.entry_count;i++) order[i]=i;
    for (i=1;i<runtime->catalog.entry_count;i++) {
        size_t key=order[i];j=i;
        while (j && (runtime->catalog.entries[order[j-1]].kind>runtime->catalog.entries[key].kind ||
               (runtime->catalog.entries[order[j-1]].kind==runtime->catalog.entries[key].kind &&
                runtime->catalog.entries[order[j-1]].id>runtime->catalog.entries[key].id))) {
            order[j]=order[j-1];j--;
        }
        order[j]=key;
    }
    if (!appendf(&w,"{\"schema\":\"fdisbull-scumm-full-resource-state-1\",\"version\":%u,\"dialect\":%u,\"reset_epoch\":%llu,\"manifest_sha256\":\"%s\",\"catalog_sha256\":\"%s\",\"index_tables\":[",runtime->version,runtime->dialect,(unsigned long long)runtime->reset_epoch,runtime->manifest_sha256,runtime->catalog_sha256)) goto fail;
    for (i=1;i<=4;i++)
        if (!appendf(&w,"%s{\"kind\":%zu,\"count\":%u,\"bounds_known\":%u,\"entries_complete\":%u}",i==1?"":",",i,runtime->catalog.resource_count[i],runtime->catalog.bounds_known[i],runtime->catalog.entries_complete[i])) goto fail;
    if (!appendf(&w,"],\"resources\":[")) goto fail;
    for (i=0;i<runtime->catalog.entry_count;i++) {
        const FullResourceEntry *e=&runtime->catalog.entries[order[i]];
        char sha[65];uint32_t scumm;
        if (!full_resource_scumm_from_kind(e->kind,&scumm)) goto fail;
        encode_sha(e->identity.sha256,sha);
        if (!appendf(&w,"%s{\"kind\":%u,\"scumm_type\":%u,\"id\":%d,\"size\":%u,\"backing\":%u,\"sha256\":\"%s\",\"view_id\":%llu,\"view_generation\":%llu,\"resident\":%u,\"locked\":%u}",i?",":"",e->kind,scumm,e->id,e->size,e->backing,sha,(unsigned long long)e->identity.view_id,(unsigned long long)e->identity.generation,e->resident,e->locked)) goto fail;
    }
    if (!appendf(&w,"]}")) goto fail;
    *written=w.length; return true;
fail:
    *written=w.length; return false;
}

bool full_resource_event_json(const FullResourceEvent *e,
    char *buffer, size_t capacity, size_t *written) {
    JsonWriter w={buffer,capacity,0};char sha[65];uint32_t i;
    if (written) *written=0;
    if (!e||!buffer||!capacity||!written) return false;
    encode_sha(e->resource_identity.sha256,sha);
    if (!appendf(&w,"{\"schema\":\"fdisbull-scumm-resource-event-1\",\"version\":%u,\"dialect\":%u,\"status\":%u,\"operation\":%u,\"handler_id\":%u,\"opcode\":%u,\"subop\":%u,\"slot\":%u,\"slot_generation_known\":%u,\"slot_generation\":%llu,\"reset_epoch\":%llu,\"retired\":%llu,\"active_view_id\":%u,\"game_is_maniac\":%u,\"active_script_context_known\":%u,\"active_script_present\":%u,\"active_script_number\":%u,\"code_sha256\":\"%s\",\"pc\":%u,\"next_pc\":%u,\"resolved_id\":%d,\"resource_kind\":%u,\"resource_scumm_type\":%u,\"resource_id\":%d,\"resource_view_id\":%llu,\"resource_generation\":%llu,\"resource_size\":%u,\"resource_backing\":%u,\"resource_sha256\":\"%s\",\"manifest_sha256\":\"%s\",\"catalog_sha256\":\"%s\",\"deltas\":[",e->version,e->dialect,e->status,e->operation,e->handler_id,e->opcode,e->subop,e->slot,e->slot_generation_known,(unsigned long long)e->slot_generation,(unsigned long long)e->reset_epoch,(unsigned long long)e->retired,e->active_view_id,e->game_is_maniac,e->active_script_context_known,e->active_script_present,e->active_script_number,e->code_sha256,e->pc,e->next_pc,e->resolved_id,e->resource_kind,e->resource_scumm_type,e->resource_id,(unsigned long long)e->resource_identity.view_id,(unsigned long long)e->resource_identity.generation,e->resource_size,e->resource_backing,sha,e->manifest_sha256,e->catalog_sha256)) goto fail;
    for (i=0;i<e->delta_count;i++) {
        if (!appendf(&w,"%s{\"field\":%u,\"before\":%u,\"after\":%u}",i?",":"",e->deltas[i].field,e->deltas[i].before,e->deltas[i].after)) goto fail;
    }
    if (!appendf(&w,"],\"scene_changes\":[")) goto fail;
    for (i=0;i<e->scene_change_count;i++) {
        const FullResourceSceneChange *c=&e->scene_changes[i];
        if (!appendf(&w,"%s{\"domain\":%u,\"field\":%u,\"subject\":%u,\"resource_scumm_type\":%u,\"resource_id\":%u,\"source_id\":%u,\"source_generation\":%llu,\"source_sha256\":\"%s\",\"before\":%llu,\"after\":%llu}",i?",":"",c->domain,c->field,c->subject,c->resource_scumm_type,c->resource_id,c->source_id,(unsigned long long)c->source_generation,c->source_sha256,(unsigned long long)c->before,(unsigned long long)c->after)) goto fail;
    }
    if (!appendf(&w,"]}")) goto fail;
    *written=w.length; return true;
fail:
    *written=w.length;return false;
}

size_t full_resource_reset_scene_changes(const FullResourceResetDelta *deltas,
    size_t delta_count, FullResourceSceneChange *out, size_t out_capacity) {
    size_t i;
    if ((!deltas&&delta_count)||(!out&&delta_count)||delta_count>out_capacity)
        return 0;
    for (i=0;i<delta_count;i++) {
        uint32_t scumm_type;
        if (!full_resource_scumm_from_kind(deltas[i].kind,&scumm_type) ||
            (deltas[i].field!=FULL_RESOURCE_DELTA_RESIDENT&&
             deltas[i].field!=FULL_RESOURCE_DELTA_LOCKED) ||
            deltas[i].id<0 || deltas[i].id>0xffff ||
            deltas[i].before>1 || deltas[i].after>1 ||
            deltas[i].before==deltas[i].after)
            return 0;
    }
    for (i=0;i<delta_count;i++) {
        uint32_t scumm_type;uint16_t field;
        (void)full_resource_scumm_from_kind(deltas[i].kind,&scumm_type);
        field=deltas[i].field==FULL_RESOURCE_DELTA_RESIDENT?
            FULL_RESOURCE_SCENE_RESIDENT:FULL_RESOURCE_SCENE_LOCKED;
        memset(&out[i],0,sizeof(out[i]));
        out[i].domain=FULL_RESOURCE_SCENE_RESOURCE;out[i].field=field;
        out[i].resource_id=(uint32_t)deltas[i].id;out[i].resource_scumm_type=scumm_type;
        out[i].subject=(scumm_type<<16)|(uint16_t)deltas[i].id;
        out[i].source_id=(uint32_t)deltas[i].identity.view_id;
        out[i].source_generation=deltas[i].identity.generation;
        encode_sha(deltas[i].identity.sha256,out[i].source_sha256);
        out[i].before=deltas[i].before;out[i].after=deltas[i].after;
    }
    return delta_count;
}

bool full_resource_reset_json(const FullResourceRuntime *runtime,
    uint64_t previous_epoch, const FullResourceResetDelta *deltas,
    size_t delta_count, char *buffer, size_t capacity, size_t *written) {
    JsonWriter w={buffer,capacity,0};size_t order[FULL_RESOURCE_RUNTIME_MAX_ROWS*2];
    size_t i,j;
    if (written) *written=0;
    if (!runtime_bound(runtime)||!buffer||!capacity||!written||
        (!deltas&&delta_count)||delta_count>FULL_RESOURCE_RUNTIME_MAX_ROWS*2||
        previous_epoch>=runtime->reset_epoch)
        return false;
    for (i=0;i<delta_count;i++) {
        size_t n;
        if ((deltas[i].field!=FULL_RESOURCE_DELTA_RESIDENT&&deltas[i].field!=FULL_RESOURCE_DELTA_LOCKED)||
            deltas[i].before>1||deltas[i].after>1||deltas[i].before==deltas[i].after)
            return false;
        for(n=0;n<runtime->catalog.entry_count;n++)
            if(runtime->catalog.entries[n].kind==deltas[i].kind&&runtime->catalog.entries[n].id==deltas[i].id)break;
        if(n==runtime->catalog.entry_count||
           runtime->catalog.entries[n].identity.view_id!=deltas[i].identity.view_id||
           runtime->catalog.entries[n].identity.generation!=deltas[i].identity.generation||
           memcmp(runtime->catalog.entries[n].identity.sha256,deltas[i].identity.sha256,32)||
           (deltas[i].field==FULL_RESOURCE_DELTA_RESIDENT&&runtime->catalog.entries[n].resident!=deltas[i].after)||
           (deltas[i].field==FULL_RESOURCE_DELTA_LOCKED&&runtime->catalog.entries[n].locked!=deltas[i].after))
            return false;
        order[i]=i;
    }
    for(i=1;i<delta_count;i++) {
        size_t key=order[i];j=i;
        while(j) {
            const FullResourceResetDelta *a=&deltas[order[j-1]],*b=&deltas[key];
            if(a->kind<b->kind||(a->kind==b->kind&&
               (a->id<b->id||(a->id==b->id&&a->field<=b->field))))break;
            order[j]=order[j-1];j--;
        }
        order[j]=key;
    }
    if(!appendf(&w,"{\"schema\":\"fdisbull-scumm-resource-reset-1\",\"from_epoch\":%llu,\"to_epoch\":%llu,\"manifest_sha256\":\"%s\",\"catalog_sha256\":\"%s\",\"deltas\":[",(unsigned long long)previous_epoch,(unsigned long long)runtime->reset_epoch,runtime->manifest_sha256,runtime->catalog_sha256))goto fail;
    for(i=0;i<delta_count;i++) {
        const FullResourceResetDelta *d=&deltas[order[i]];uint32_t scumm_type;char sha[65];
        if(!full_resource_scumm_from_kind(d->kind,&scumm_type))goto fail;
        encode_sha(d->identity.sha256,sha);
        if(!appendf(&w,"%s{\"kind\":%u,\"scumm_type\":%u,\"id\":%d,\"field\":%u,\"before\":%u,\"after\":%u,\"view_id\":%llu,\"view_generation\":%llu,\"sha256\":\"%s\"}",i?",":"",d->kind,scumm_type,d->id,d->field,d->before,d->after,(unsigned long long)d->identity.view_id,(unsigned long long)d->identity.generation,sha))goto fail;
    }
    if(!appendf(&w,"]}"))goto fail;
    *written=w.length;return true;
fail:
    *written=w.length;return false;
}

bool full_resource_snapshot_digest(const FullResourceRuntime *runtime,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    FullResourceDigestBytes digest_fn, void *opaque,
    char *json_buffer, size_t json_capacity,
    char digest_out[FULL_RESOURCE_SHA256_HEX]) {
    size_t written;
    return digest_fn && digest_out &&
        full_resource_snapshot_json(runtime,verify_bytes,verify_opaque,json_buffer,json_capacity,&written) &&
        digest_fn((const uint8_t *)json_buffer,written,digest_out,opaque) &&
        is_hex(digest_out);
}
