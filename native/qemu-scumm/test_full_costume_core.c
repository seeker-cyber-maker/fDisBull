/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Full executor integration for the bounded invisible costume assignment. */
#include <assert.h>
#include <string.h>
#include "full_runtime.h"
static uint8_t raw[128];
static bool verify_asset(const uint8_t *bytes,size_t size,const char *sha)
{
    return size==sizeof(raw) && sha[0]=='c' && !memcmp(bytes,raw,size);
}

int main(void)
{
    const uint8_t code[] = {0x13, 0x01, 0x2a, 0x04, 0x00};
    int32_t variables[128] = {0};
    ActorLogicActor actors[2] = {0};
    ActorCostumeLive costumes[2] = {0};
    uint16_t palette[512];
    for (size_t n = 0; n < 512; ++n) palette[n] = 77;
    actors[1].costume = 7;
    actors[1].generation = 4;
    costumes[1].data.anim_counter = 8;
    ActorCostumeContext context = {.count = 2, .current = costumes,
                                    .old_bundle_no_new_costumes = true};
    ScummFullState full = {.vars = variables, .variable_count = 128,
                           .actor_enabled = true, .capture_scene = true, .actor_palette = palette,
                           .actor_palette_count = 512, .costume_context = &context};
    full.actor.state = (ActorLogicState){.actors = actors, .actor_count = 2, .reset_epoch = 1};
    ScummState cpu = {0};
    ScummFullCapture capture;

    assert(scumm_full_execute(2, 0, code, sizeof(code), &cpu, &full, &capture));
    assert(cpu.pc == 4 && cpu.retired == 1 && actors[1].costume == 42);
    assert(costumes[1].data.needs_init && costumes[1].data.anim_counter == 0);
    assert(costumes[1].data.current[0] == UINT16_MAX && palette[256] == 0 && palette[271] == 15);
    assert(capture.has_costume_change && capture.costume_actor == 1);
    assert(capture.costume_before == 7 && capture.costume_after == 42);
    assert(capture.costume_palette_before[0] == 77 && capture.costume_palette_after[0] == 0);

    cpu = (ScummState){0};
    actors[1].visible = true;
    ActorCostumeLive before = costumes[1];
    assert(!scumm_full_execute(2, 0, code, sizeof(code), &cpu, &full, &capture));
    assert(cpu.status == S_BLOCKED && cpu.pc == 0 && cpu.retired == 0);
    assert(actors[1].costume == 42 && !memcmp(&before, &costumes[1], sizeof(before)));

    /* Ordinary frame 0 loads one immutable costume transactionally. */
    const uint8_t animate[] = {0x11, 0x01, 0x00, 0x00};
    raw[0]=128;raw[4]=3;raw[5]=0x58;raw[7]=60;raw[41]=70;raw[62]=0x11;
    raw[70]=0;raw[71]=0x80;raw[72]=2;raw[73]=0x82;
    FullResourceEntry entry={.kind=FULL_RESOURCE_COSTUME,.id=5,.backing=FULL_RESOURCE_BACKING_AVAILABLE,
        .resident=0,.locked=1,.bytes=raw,.size=sizeof(raw),.identity={.view_id=1u<<29,.generation=4}};
    memset(entry.identity.sha256,0xcc,32);
    FullResourceEntry shadow[1];full.resource_context_enabled=true;full.resource_entries=&entry;
    full.resource_shadow=shadow;full.resource_runtime.catalog.entries=&entry;full.resource_runtime.catalog.entry_count=1;
    full.resource_runtime.catalog.bounds_known[FULL_RESOURCE_COSTUME]=1;
    full.resource_runtime.catalog.resource_count[FULL_RESOURCE_COSTUME]=6;full.costume_verify=verify_asset;
    full.view_id=1;memset(full.active_code_sha256,'a',64);memset(full.actor.catalog_sha256,'b',64);
    full.actor.state.room_context_known=true;full.actor.state.current_room=2;
    actors[1].visible=false;actors[1].room=2;actors[1].costume=5;actors[1].facing=270;actors[1].need_redraw=false;
    for(unsigned n=0;n<16;n++)costumes[1].data.frame[n]=UINT16_MAX;
    costumes[1].anim_progress=8;costumes[1].data.anim_counter=6;cpu=(ScummState){0};
    assert(scumm_full_execute(2,0,animate,sizeof(animate),&cpu,&full,&capture));
    assert(cpu.retired==1 && entry.resident==1 && entry.locked==1 && actors[1].need_redraw);
    assert(costumes[1].data.current[0]==0x8002 && capture.costume_resource_loaded && capture.costume_trace_count==1);

    /* A known out-of-range costume ID faults before actor or resource mutation. */
    cpu=(ScummState){0};actors[1].costume=6;actors[1].need_redraw=false;before=costumes[1];
    assert(!scumm_full_execute(2,0,animate,sizeof(animate),&cpu,&full,&capture));
    assert(cpu.status==S_FAULT && cpu.fault==S_BAD_RESOURCE && cpu.retired==0 && cpu.pc==0);
    assert(!actors[1].need_redraw && !memcmp(&before,&costumes[1],sizeof(before)) && entry.resident==1);

    /* Redirects resolve exactly once: a resolved 56 is a frame, not a new redirect. */
    const uint8_t redirect[] = {0x11, 0x01, 0xe0, 0x00};
    uint8_t redirects[10] = {0};redirects[5]=56;full.actor_redirect_frames=redirects;
    actors[1].costume=0;cpu=(ScummState){0};
    assert(scumm_full_execute(2,0,redirect,sizeof(redirect),&cpu,&full,&capture));
    assert(cpu.retired==1 && cpu.pc==3);
    redirects[5]=62;cpu=(ScummState){0};
    assert(!scumm_full_execute(2,0,redirect,sizeof(redirect),&cpu,&full,&capture));
    assert(cpu.status==S_FAULT && cpu.fault==S_OPCODE && cpu.retired==0 && cpu.pc==0);

    /* Visible, nonmoving room-zero assignment preserves hide/reset order. */
    ActorCostumePresentation presentations[2]={{0}};
    ActorPresentationContext presentation={.count=2,.current=presentations};
    full.presentation_context=&presentation;full.actor.state.current_room=0;
    actors[1].visible=true;actors[1].moving=0;actors[1].need_redraw=true;actors[1].costume=5;
    costumes[1].data.needs_init=false;costumes[1].data.sound_counter=3;costumes[1].data.sound_pos=2;cpu=(ScummState){0};
    assert(scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
    assert(cpu.retired==1 && actors[1].costume==42 && !actors[1].visible && !actors[1].need_redraw);
    assert(presentations[1].need_bg_reset && costumes[1].data.sound_counter==0 && capture.has_visible_change);
    assert(capture.visible_change.delta_count>0 && capture.visible_change.delta[0].field==26);
    actors[1].visible=true;actors[1].moving=1;presentations[1].need_bg_reset=false;cpu=(ScummState){0};
    before=costumes[1];
    assert(!scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
    assert(cpu.status==S_BLOCKED && cpu.retired==0 && actors[1].visible && !presentations[1].need_bg_reset);
    assert(!memcmp(&before,&costumes[1],sizeof(before)));
    return 0;
}
