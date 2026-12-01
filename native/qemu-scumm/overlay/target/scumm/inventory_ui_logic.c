/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "inventory_ui_logic.h"
#include <limits.h>
#include <string.h>

#define USERSTATE_IFACE_SENTENCE 0x20u
#define USERSTATE_IFACE_INVENTORY 0x40u

static int32_t get_verb_slot(const ScummRuntime *runtime,int32_t id) {
    for(unsigned i=1;i<SCUMM_VERBS;i++)
        if((int32_t)runtime->verbs[i].id==id&&runtime->verbs[i].saveid==0)return (int32_t)i;
    return 0;
}

ScummInventoryUiStatus scumm_inventory_ui_plan(
    const ScummRuntime *runtime,const int32_t *vars,size_t variable_count,
    unsigned version,unsigned dialect,
    ScummInventoryUiOperation operation,const ObjectInventoryHeadlessUI *ui,
    ScummInventoryUiPlan *p) {
    if(!p)return SCUMM_INVENTORY_UI_INVALID;
    memset(p,0,sizeof *p);p->sentence_verb_slot=-1;
    if(!runtime||!ui||!ui->initialized||ui->strip_count==0||variable_count>UINT32_MAX||
       (unsigned)operation>SCUMM_INVENTORY_UI_SCRIPT_EX||version>2||dialect!=SCUMM_DIALECT_CLASSIC) {
        p->status=SCUMM_INVENTORY_UI_INVALID;return p->status;
    }
    p->version=(uint8_t)version;p->dialect=(uint8_t)dialect;p->operation=(uint8_t)operation;
    p->ui_epoch=ui->epoch;p->ui_generation=ui->generation;
    p->user_state_before=runtime->user_state;p->mouse_over_before=ui->mouse_over_box;
    p->mouse_over_after=-1;p->inventory_redraw_entered=1;
    p->inventory_ui_active=(runtime->user_state&USERSTATE_IFACE_INVENTORY)!=0;
    if(p->inventory_ui_active){
        p->needs=SCUMM_INVENTORY_UI_NEED_INVENTORY_RENDER;
        p->status=SCUMM_INVENTORY_UI_PENDING_RENDERER;return p->status;
    }
    p->inventory_hidden_return=1;
    if(operation==SCUMM_INVENTORY_UI_SCRIPT||version==0){
        p->status=SCUMM_INVENTORY_UI_READY;return p->status;
    }
    p->sentence_called=1;
    if(!vars||variable_count<=26){
        p->needs=SCUMM_INVENTORY_UI_NEED_VARIABLES;
        p->status=SCUMM_INVENTORY_UI_NEEDS_CONTEXT;return p->status;
    }
    p->variable_count=(uint32_t)variable_count;p->verb_count=SCUMM_VERBS;
    p->sentence_verb_value=vars[26];
    p->sentence_verb_slot=get_verb_slot(runtime,p->sentence_verb_value);
    p->sentence_lookup_done=1;
    p->sentence_ui_active=(runtime->user_state&USERSTATE_IFACE_SENTENCE)!=0;
    if(p->sentence_ui_active){
        p->needs=SCUMM_INVENTORY_UI_NEED_SENTENCE_RENDER;
        p->status=SCUMM_INVENTORY_UI_PENDING_RENDERER;return p->status;
    }
    p->sentence_hidden_return=1;p->status=SCUMM_INVENTORY_UI_READY;return p->status;
}

ScummInventoryUiStatus scumm_inventory_ui_apply(
    ScummRuntime *runtime,const int32_t *vars,size_t variable_count,
    unsigned version,unsigned dialect,
    ScummInventoryUiOperation operation,ObjectInventoryHeadlessUI *ui,
    const ScummInventoryUiPlan *p) {
    if(!runtime||!ui||!p)return SCUMM_INVENTORY_UI_INVALID;
    if(p->status!=SCUMM_INVENTORY_UI_READY||!ui->initialized||
       p->version!=version||p->dialect!=dialect||p->operation!=(uint8_t)operation||
       p->ui_epoch!=ui->epoch||p->ui_generation!=ui->generation||
       p->user_state_before!=runtime->user_state||p->mouse_over_before!=ui->mouse_over_box||
       (runtime->user_state&USERSTATE_IFACE_INVENTORY))return SCUMM_INVENTORY_UI_STALE;
    if(operation==SCUMM_INVENTORY_UI_SCRIPT_EX&&version>0){
        if(!vars||variable_count<=26||!p->sentence_lookup_done||
           p->variable_count!=variable_count||p->verb_count!=SCUMM_VERBS||
           vars[26]!=p->sentence_verb_value||
           get_verb_slot(runtime,p->sentence_verb_value)!=p->sentence_verb_slot||
           ((runtime->user_state&USERSTATE_IFACE_SENTENCE)!=0)!=p->sentence_ui_active)
            return SCUMM_INVENTORY_UI_STALE;
    }
    if(p->mouse_over_after!=ui->mouse_over_box){
        if(ui->generation==UINT64_MAX)return SCUMM_INVENTORY_UI_INVALID;
        ui->mouse_over_box=p->mouse_over_after;ui->generation++;
    }
    return SCUMM_INVENTORY_UI_READY;
}
