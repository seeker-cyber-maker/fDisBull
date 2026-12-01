/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qemu/cutils.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "hw/boards.h"
#include "hw/loader.h"
#include "exec/address-spaces.h"
#include "system/reset.h"
#include "target/scumm/cpu.h"
#include "target/scumm/audio_catalog.h"
#include "target/scumm/dialog_catalog.h"
#include "target/scumm/verb_catalog.h"
static bool verb_digest_verify(const uint8_t *bytes,size_t size,const char expected[65],void *opaque)
{
 (void)opaque;g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 return actual && !strcmp(actual,expected);
}
static bool room_mapping_digest(const uint8_t *bytes,size_t size,char out[65],void *opaque)
{
 (void)opaque;g_autofree char *value=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 if(!value)return false;memcpy(out,value,65);return true;
}
static bool room_mapping_verify(const ScummViewResource *resource,void *opaque)
{
 MemoryRegion *region=opaque;return region&&memory_region_is_rom(region)&&memory_region_is_mapped(region)&&memory_region_get_ram_ptr(region)==resource->bytes;
}
#define TYPE_SCUMM_TEST_MACHINE MACHINE_TYPE_NAME("scumm-test")
OBJECT_DECLARE_SIMPLE_TYPE(ScummTestMachineState,SCUMM_TEST_MACHINE)
struct ScummTestMachineState {
 MachineState parent_obj;
 unsigned version;
 bool initialized,selected,root_slot,multi_global,room_transitions,room_objects;
 MemoryRegion script_banks,room_banks;
 MemoryRegion *full_banks,*full_room_banks;
 char *resource_manifest,*object_receipt,*full_catalog;
 ScummCPU *cpu;
};
static char *get_version(Object *obj,Error **errp){return g_strdup_printf("%u",SCUMM_TEST_MACHINE(obj)->version);}
static void set_version(Object *obj,const char *v,Error **errp)
{
 ScummTestMachineState *m=SCUMM_TEST_MACHINE(obj);
 if(m->initialized||strlen(v)!=1||v[0]<'0'||v[0]>'2'){
  error_setg(errp,"SCUMM version must be startup-only 0, 1, or 2");return;}
 m->version=v[0]-'0';m->selected=true;
}
static char *get_resource_manifest(Object *obj,Error **errp)
{return g_strdup(SCUMM_TEST_MACHINE(obj)->resource_manifest);}
static void set_resource_manifest(Object *obj,const char *value,Error **errp)
{
 ScummTestMachineState *m=SCUMM_TEST_MACHINE(obj);
 if(m->initialized||!value||!*value){
  error_setg(errp,"SCUMM resource-manifest requires a nonempty startup-only path");return;
 }
 g_free(m->resource_manifest);m->resource_manifest=g_strdup(value);
}
static char *get_full_catalog(Object *obj,Error **errp)
{return g_strdup(SCUMM_TEST_MACHINE(obj)->full_catalog);}
static void set_full_catalog(Object *obj,const char *value,Error **errp)
{
 ScummTestMachineState *machine=SCUMM_TEST_MACHINE(obj);
 if(machine->initialized||!value||!*value){error_setg(errp,"full-catalog requires a nonempty startup-only path");return;}
 g_free(machine->full_catalog);machine->full_catalog=g_strdup(value);
}
static bool get_root(Object *obj, Error **errp)
{
    return SCUMM_TEST_MACHINE(obj)->root_slot;
}
static void set_root(Object *obj, bool value, Error **errp)
{
    ScummTestMachineState *machine = SCUMM_TEST_MACHINE(obj);
    if (machine->initialized) {
        error_setg(errp, "root-slot is startup-only");
        return;
    }
    machine->root_slot = value;
}
static bool get_multi(Object *obj, Error **errp)
{
    return SCUMM_TEST_MACHINE(obj)->multi_global;
}
static void set_multi(Object *obj, bool value, Error **errp)
{
    ScummTestMachineState *machine = SCUMM_TEST_MACHINE(obj);
    if (machine->initialized) {
        error_setg(errp, "multi-global is startup-only");
        return;
    }
    machine->multi_global = value;
}
static bool get_room_transitions(Object *obj, Error **errp)
{
    return SCUMM_TEST_MACHINE(obj)->room_transitions;
}
static void set_room_transitions(Object *obj, bool value, Error **errp)
{
    ScummTestMachineState *machine = SCUMM_TEST_MACHINE(obj);
    if (machine->initialized) {
        error_setg(errp, "room-transitions is startup-only");
        return;
    }
    machine->room_transitions = value;
}
static bool get_room_objects(Object *obj, Error **errp)
{
    return SCUMM_TEST_MACHINE(obj)->room_objects;
}
static void set_room_objects(Object *obj, bool value, Error **errp)
{
    ScummTestMachineState *machine = SCUMM_TEST_MACHINE(obj);
    if (machine->initialized) { error_setg(errp, "room-objects is startup-only"); return; }
    machine->room_objects = value;
}
static char *get_object_receipt(Object *obj, Error **errp)
{
    return g_strdup(SCUMM_TEST_MACHINE(obj)->object_receipt);
}
static void set_object_receipt(Object *obj, const char *value, Error **errp)
{
    ScummTestMachineState *machine = SCUMM_TEST_MACHINE(obj);
    if (machine->initialized || !value || !*value) {
        error_setg(errp, "object-receipt requires a nonempty startup-only path"); return;
    }
    g_free(machine->object_receipt);
    machine->object_receipt = g_strdup(value);
}
static ram_addr_t fix_ram(ram_addr_t size){return SCUMM_CODE_MAX;}
static void machine_init(MachineState *m)
{
 ScummTestMachineState *sm=SCUMM_TEST_MACHINE(m);sm->initialized=true;
 if(!sm->selected||!m->kernel_filename||m->ram_size!=SCUMM_CODE_MAX){
  error_report("scumm-test requires version=0|1|2, raw -kernel and fixed RAM");exit(1);}
 if(sm->full_catalog && (sm->resource_manifest||sm->root_slot||sm->multi_global||sm->room_transitions||sm->room_objects||sm->object_receipt)){
  error_report("SCUMM full-catalog cannot be combined with legacy bank profiles");exit(1);
 }
 if (sm->room_objects && (!sm->room_transitions || !sm->object_receipt)) {
  error_report("SCUMM room-objects requires room-transitions and object-receipt"); exit(1);
 }
 if (!sm->room_objects && sm->object_receipt) {
  error_report("SCUMM object-receipt requires room-objects"); exit(1);
 }
 if (sm->room_transitions && !sm->multi_global) {
  error_report("SCUMM room-transitions requires multi-global");
  exit(1);
 }
 if (sm->multi_global && !sm->root_slot) {
  error_report("SCUMM multi-global requires root-slot");
  exit(1);
 }
 if (sm->root_slot && (!sm->resource_manifest || sm->version != 2)) {
  error_report("SCUMM root-slot requires version=2 and resource-manifest");
  exit(1);
 }
 if(sm->resource_manifest&&sm->version!=2){
  error_report("SCUMM resource-manifest requires version=2");exit(1);
 }
 memory_region_add_subregion(get_system_memory(),0,m->ram);
 ScummCPU *cpu=SCUMM_CPU(cpu_create(MACHINE_GET_CLASS(m)->default_cpu_type));
 sm->cpu=cpu;qemu_register_resettable(OBJECT(cpu));
 FILE *fp=fopen(m->kernel_filename,"rb");
 if(!fp){error_report("cannot open script: %s",strerror(errno));exit(1);}
 size_t size=fread(cpu->code,1,sizeof(cpu->code),fp);bool bad=ferror(fp);fclose(fp);
 if(bad||!size||size>SCUMM_CODE_MAX){error_report("raw script must be 1..65536 bytes");exit(1);}
 cpu->env.version=sm->version;cpu->env.code_size=size;
 g_autofree char *digest=g_compute_checksum_for_data(G_CHECKSUM_SHA256,cpu->code,size);
 pstrcpy(cpu->sha256,sizeof(cpu->sha256),digest);
 if(sm->full_catalog){
  Error *error=NULL;unsigned dialect;
  if(!scumm_full_catalog_load(sm->full_catalog,cpu->code,size,sm->version,&dialect,&cpu->full,cpu->full_catalog_sha256,&error)){
   error_prepend(&error,"SCUMM_FULL: ");error_report_err(error);exit(1);
  }
  cpu->full.vars=g_new0(int32_t,cpu->full.variable_count);
  if(cpu->full.actor_enabled && cpu->full.actor_ego_var>=0)cpu->full.vars[cpu->full.actor_ego_var]=cpu->full.actor.state.ego_actor;
  if(cpu->full.audio_context){
   /* This machine instantiates no sound, mixer, MIDI, CD or music backend.
    * Any future backend registration must invalidate this generation. */
   cpu->full.audio_native=(AudioHeadlessNativeConfig){.module_identity=sm,.config_generation=1,.config_known=1,.midi_queue_known=1,.midi_queue_empty=1,
    .cd=AUDIO_HEADLESS_BACKEND_ABSENT,.mixer=AUDIO_HEADLESS_BACKEND_ABSENT,.midi=AUDIO_HEADLESS_BACKEND_ABSENT,.music_engine=AUDIO_HEADLESS_BACKEND_ABSENT};
   if(audio_headless_bind(&cpu->full.audio_adapter,&cpu->full.audio_native,&cpu->full.audio_context->current,&cpu->full.audio_context->initial,cpu->full_catalog_sha256,&cpu->full.resource_runtime,cpu->full.vars,cpu->full.variable_count)!=AUDIO_HEADLESS_READY){error_report("SCUMM_FULL: audio headless profile is not admissible");exit(1);}
  }
  if(cpu->full.dialog_declaration){
   /* Actual machine owns an absent sound backend; no observation is supplied
    * by the catalog. Speech starts inactive in the audio/resource epoch. */
   cpu->full.audio_talk=(AudioTalkState){.epoch=cpu->full.resource_epoch,.handle_state=1};
   cpu->full.initial_audio_talk=cpu->full.audio_talk;cpu->full.audio_talk_enabled=true;
   if(!dialog_catalog_finalize(cpu->full.dialog_declaration,&cpu->full.audio_adapter,&cpu->full.audio_native,
       &cpu->full.audio_talk,cpu->full.resource_game_maniac,cpu->full.actor_enabled?&cpu->full.actor:NULL,&cpu->full.dialog_context,&error)){
    error_prepend(&error,"SCUMM_FULL: ");error_report_err(error);exit(1);
   }
   dialog_declaration_free(cpu->full.dialog_declaration);cpu->full.dialog_declaration=NULL;
  }
  cpu->env.full_mode=true;cpu->env.dialect=dialect;cpu->env.events3=true;
  cpu->event3=scumm_event3_new(cpu->trace->epoch);
  cpu->full_resource=(ScummViewResource){.bytes=cpu->code,.size=size,.id=cpu->full.root_script_id,.kind=0,.version=sm->version,.dialect=dialect,.guest_base=0};
  pstrcpy(cpu->full_resource.sha256,sizeof(cpu->full_resource.sha256),digest);
  ScummCodeView view={.resource=&cpu->full_resource,.body_offset=0,.body_size=size,.entry_pc=0,.source_kind=0};
  pstrcpy(view.body_sha256,sizeof(view.body_sha256),digest);
  uint32_t room_count=0;
  if(cpu->full.scheduler_enabled&&cpu->full.room_owned_context&&cpu->full.room_owned_context->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&cpu->full.resource_context_enabled){
   for(size_t n=0;n<cpu->full.resource_runtime.catalog.entry_count;n++){FullResourceEntry *e=&cpu->full.resource_runtime.catalog.entries[n];if(e->kind==FULL_RESOURCE_ROOM&&e->backing==FULL_RESOURCE_BACKING_AVAILABLE&&e->bytes&&e->size)room_count++;}
  }
  uint32_t view_capacity=cpu->full.resource_count+1+2*room_count;
  cpu->full_views=g_new0(ScummCodeView,view_capacity);
  cpu->full_registry=(ScummViewRegistry){.views=cpu->full_views,.capacity=view_capacity};
  if(!scumm_view_intern(&cpu->full_registry,&view,&cpu->env.view_id)){error_report("SCUMM_FULL: cannot bind root source view");exit(1);}
  cpu->full.view_id=cpu->env.view_id;cpu->env.full_fetch_base=0;cpu->env.full_memory_limit=SCUMM_CODE_MAX;
  uint64_t base=SCUMM_CODE_MAX;
  if(cpu->full.resource_count){
   sm->full_banks=g_new0(MemoryRegion,cpu->full.resource_count);
   for(unsigned n=0;n<cpu->full.resource_count;n++){
    ScummFullResource *resource=&cpu->full.resources[n];
    size_t rounded=(resource->source.size+TARGET_PAGE_SIZE-1)&~(size_t)(TARGET_PAGE_SIZE-1);
    if(base+rounded>UINT32_MAX){error_report("SCUMM_FULL: resource address limit exceeded");exit(1);}
    g_autofree char *name=g_strdup_printf("scumm.full-script-%u",resource->source.id);
    memory_region_init_ram(&sm->full_banks[n],NULL,name,rounded,&error);
    if(error){error_report_err(error);exit(1);}
    uint8_t *backing=memory_region_get_ram_ptr(&sm->full_banks[n]);
    memcpy(backing,resource->staged_bytes,resource->source.size);g_free(resource->staged_bytes);resource->staged_bytes=NULL;
    resource->source.bytes=backing;resource->source.guest_base=base;
    memory_region_set_readonly(&sm->full_banks[n],true);memory_region_add_subregion(get_system_memory(),base,&sm->full_banks[n]);
    ScummCodeView script_view={.resource=&resource->source,.body_size=resource->source.size,.source_kind=1};
    pstrcpy(script_view.body_sha256,sizeof(script_view.body_sha256),resource->source.sha256);
    if(!scumm_view_intern(&cpu->full_registry,&script_view,&resource->view_id)){error_report("SCUMM_FULL: cannot bind script view");exit(1);}
    base+=rounded;
   }
  }
  if(room_count){
   sm->full_room_banks=g_new0(MemoryRegion,room_count);cpu->full_room_executables=g_new0(ScummRoomExecutable,room_count);
   for(size_t n=0;n<cpu->full.resource_runtime.catalog.entry_count;n++){
    FullResourceEntry *e=&cpu->full.resource_runtime.catalog.entries[n];
    if(e->kind!=FULL_RESOURCE_ROOM||e->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!e->bytes||!e->size)continue;
    uint32_t index=cpu->full_room_executable_count++;ScummRoomExecutable *room=&cpu->full_room_executables[index];MemoryRegion *region=&sm->full_room_banks[index];
    uint64_t rounded=((uint64_t)e->size+TARGET_PAGE_SIZE-1)&~((uint64_t)TARGET_PAGE_SIZE-1);
    if(base+rounded>UINT32_MAX){error_report("SCUMM_FULL: room resource address limit exceeded");exit(1);}
    g_autofree char *name=g_strdup_printf("scumm.full-room-%d",e->id);memory_region_init_ram(region,NULL,name,rounded,&error);
    if(error){error_report_err(error);exit(1);}uint8_t *backing=memory_region_get_ram_ptr(region);memcpy(backing,e->bytes,e->size);
    memory_region_set_readonly(region,true);memory_region_add_subregion(get_system_memory(),base,region);
    room->catalog_index=n;room->source=(ScummViewResource){.bytes=backing,.size=e->size,.id=e->id,.kind=FULL_RESOURCE_SCUMM_ROOM,.version=sm->version,.dialect=dialect,.guest_base=base};
    if(!room_mapping_digest(backing,e->size,room->source.sha256,NULL)){error_report("SCUMM_FULL: room resource digest failed");exit(1);}
    ScummCodeView room_view;
    room->exit_status=room_exec_view_plan(e,&room->source,ROOM_EXEC_EXIT,room_mapping_digest,room_mapping_verify,region,&room_view);
    if(room->exit_status==ROOM_EXEC_VIEW_STALE){error_report("SCUMM_FULL: room resource mapping mismatch");exit(1);}
    if(room->exit_status==ROOM_EXEC_VIEW_READY&&!scumm_view_intern(&cpu->full_registry,&room_view,&room->exit_view)){error_report("SCUMM_FULL: room exit view capacity");exit(1);}
    room->entry_status=room_exec_view_plan(e,&room->source,ROOM_EXEC_ENTRY,room_mapping_digest,room_mapping_verify,region,&room_view);
    if(room->entry_status==ROOM_EXEC_VIEW_STALE){error_report("SCUMM_FULL: room resource mapping mismatch");exit(1);}
    if(room->entry_status==ROOM_EXEC_VIEW_READY&&!scumm_view_intern(&cpu->full_registry,&room_view,&room->entry_view)){error_report("SCUMM_FULL: room entry view capacity");exit(1);}
    base+=rounded;
   }
  }
  cpu->env.full_memory_limit=base;
  if(cpu->full.verb_declaration){
   VerbDeclaration *d=cpu->full.verb_declaration;
   cpu->full.verb_authority=g_new0(VerbAuthority,1);
   cpu->full.verb_complement=g_new0(VerbComplement,1);
   cpu->full.verb_provenance=g_new0(ScummVerbProvenance,1);
   if(!verb_authority_init(cpu->full.verb_authority,&cpu->runtime,cpu->full.verb_provenance,
        &cpu->full_registry,sm->version,cpu->full_catalog_sha256,d->verbs,&d->provenance,1,verb_digest_verify,NULL) ||
      !verb_complement_init_full(cpu->full.verb_complement,&cpu->runtime,cpu->full.verb_provenance,
        &cpu->full_registry,sm->version,cpu->full_catalog_sha256,d->complement,d->verb_mouse_over,1)){
    error_report("SCUMM_FULL: verb authority source admission failed");exit(1);
   }
  }
  if(cpu->full.scheduler_enabled){
   cpu->scheduler=g_new0(ScummScheduler,1);cpu->root_enabled=true;cpu->env.multiglobal=true;
   scumm_multi_reset(cpu);
  }
 }

 if(sm->resource_manifest){
  Error *err=NULL;
  if(!scumm_resource_bank_load(sm->resource_manifest,cpu->code,size,
                                &cpu->runtime,&cpu->bank,sm->room_objects,&err)){
   error_report_err(err);exit(1);
  }
 }
 if (sm->room_objects) {
  Error *error = NULL;
  if (!scumm_object_receipt_load(sm->object_receipt, cpu->bank, &error)) {
   error_report_err(error); exit(1);
  }
  cpu->objects_enabled = true;
  cpu->runtime.object_mode = true;
  scumm_object_reset(cpu);
 }
 cpu->root_code_size = size;
 if (sm->multi_global) {
  Error *error = NULL;
  memory_region_init_ram(&sm->script_banks, NULL, "scumm.script-banks",
                         255u * SCUMM_CODE_MAX, &error);
  if (error) { error_report_err(error); exit(1); }
  uint8_t *banks = memory_region_get_ram_ptr(&sm->script_banks);
  for (unsigned id = 1; id < SCUMM_RESOURCE_SLOTS; ++id) {
   ScummResource *resource = &cpu->runtime.resources[S_RES_SCRIPT][id];
   if (resource->available)
    memcpy(banks + (id - 1u) * SCUMM_CODE_MAX,
           cpu->bank->bytes[S_RES_SCRIPT][id] + 4, resource->size - 4);
  }
  memory_region_set_readonly(&sm->script_banks, true);
  memory_region_add_subregion(get_system_memory(), SCUMM_CODE_MAX, &sm->script_banks);
  cpu->env.multiglobal = true;
  cpu->runtime.multiglobal = true;
 }
 if (sm->room_transitions) {
  Error *error = NULL;
  memory_region_init_ram(&sm->room_banks, NULL, "scumm.room-banks",
                         255u * SCUMM_CODE_MAX, &error);
  if (error) { error_report_err(error); exit(1); }
  uint8_t *banks = memory_region_get_ram_ptr(&sm->room_banks);
  for (unsigned id = 1; id < SCUMM_RESOURCE_SLOTS; ++id) {
   ScummResource *resource = &cpu->runtime.resources[S_RES_ROOM][id];
   if (!resource->available || resource->size < 28) continue;
   const uint8_t *room = cpu->bank->bytes[S_RES_ROOM][id];
   unsigned offset = room[26] | ((unsigned)room[27] << 8);
   if (offset >= 28 && offset < resource->size) {
    cpu->room_entry_offset[id] = offset;
    memcpy(banks + (id - 1u) * SCUMM_CODE_MAX, room + offset, resource->size - offset);
   }
  }
  memory_region_set_readonly(&sm->room_banks, true);
  memory_region_add_subregion(get_system_memory(), 257u * SCUMM_CODE_MAX, &sm->room_banks);
  cpu->room.enabled = true;
  cpu->runtime.room_transitions = true;
 }
 if (sm->root_slot) {
  cpu->root_enabled = true;
  cpu->scheduler = g_new0(ScummScheduler, 1);
  if (!scumm_sched_root_init(cpu->scheduler, cpu->runtime.script_id)) {
   error_report("SCUMM root-slot requires a nonzero script id");
   exit(1);
  }
 }
 if (sm->multi_global) scumm_multi_reset(cpu);
 rom_add_blob_fixed("scumm.script",cpu->code,size,0);memory_region_set_readonly(m->ram,true);
}
static void machine_class(ObjectClass *oc,void *data)
{
 MachineClass *mc=MACHINE_CLASS(oc);mc->desc="Bounded early SCUMM processor experiment";
 mc->init=machine_init;mc->default_cpu_type=TYPE_SCUMM_CPU;mc->default_ram_size=SCUMM_CODE_MAX;
 mc->default_ram_id="scumm.code";mc->fixup_ram_size=fix_ram;
 mc->no_cdrom=true;mc->no_floppy=true;mc->no_parallel=true;mc->max_cpus=1;
 object_class_property_add_str(oc,"version",get_version,set_version);
 object_class_property_add_str(oc,"resource-manifest",get_resource_manifest,set_resource_manifest);
 object_class_property_add_str(oc,"full-catalog",get_full_catalog,set_full_catalog);
 object_class_property_add_bool(oc, "root-slot", get_root, set_root);
 object_class_property_add_bool(oc, "multi-global", get_multi, set_multi);
 object_class_property_add_bool(oc, "room-transitions", get_room_transitions, set_room_transitions);
 object_class_property_add_bool(oc, "room-objects", get_room_objects, set_room_objects);
 object_class_property_add_str(oc, "object-receipt", get_object_receipt, set_object_receipt);
}
static void machine_finalize(Object *obj)
{
 ScummTestMachineState *m=SCUMM_TEST_MACHINE(obj);
 if(m->cpu)qemu_unregister_resettable(OBJECT(m->cpu));
 g_free(m->resource_manifest);
 g_free(m->object_receipt);
 g_free(m->full_catalog);
}
static const TypeInfo machine_type={.name=TYPE_SCUMM_TEST_MACHINE,.parent=TYPE_MACHINE,
 .instance_size=sizeof(ScummTestMachineState),.class_init=machine_class,
 .instance_finalize=machine_finalize};
static void register_machine(void){type_register_static(&machine_type);}
type_init(register_machine)
