/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/inventory_ui_logic.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void ui_init(ObjectInventoryHeadlessUI *ui,int32_t hover) {
    uint8_t strips[8]={0};
    assert(object_inventory_headless_ui_init(ui,9,8,0,7,strips,0,0,0,false,hover)==OIHH_READY);
}
static void hidden_runinventory(void) {
    ScummRuntime runtime={0};ObjectInventoryHeadlessUI ui={0};ui_init(&ui,3);
    ScummInventoryUiPlan p;
    assert(scumm_inventory_ui_plan(&runtime,NULL,0,0,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(p.inventory_redraw_entered&&p.inventory_hidden_return&&!p.sentence_called);
    assert(scumm_inventory_ui_apply(&runtime,NULL,0,0,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(ui.mouse_over_box==-1&&ui.generation==1);
    object_inventory_headless_ui_free(&ui);
}
static void versioned_ex_hidden_path(void) {
    ScummRuntime runtime={0};ObjectInventoryHeadlessUI ui={0};ui_init(&ui,4);
    runtime.verbs[1].id=12;runtime.verbs[1].saveid=1;
    runtime.verbs[4].id=12;runtime.verbs[4].saveid=0;
    int32_t vars[38]={0};vars[26]=12;ScummInventoryUiPlan p;
    assert(scumm_inventory_ui_plan(&runtime,vars,38,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(p.sentence_called&&p.sentence_lookup_done&&p.sentence_hidden_return&&
      p.sentence_verb_value==12&&p.sentence_verb_slot==4);
    assert(scumm_inventory_ui_apply(&runtime,vars,38,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(ui.mouse_over_box==-1);
    object_inventory_headless_ui_free(&ui);
}
static void v0_ex_skips_sentence(void) {
    ScummRuntime runtime={0};ObjectInventoryHeadlessUI ui={0};ui_init(&ui,2);
    ScummInventoryUiPlan p;
    assert(scumm_inventory_ui_plan(&runtime,NULL,0,0,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(p.inventory_hidden_return&&!p.sentence_called&&!p.sentence_lookup_done);
    assert(scumm_inventory_ui_apply(&runtime,NULL,0,0,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    object_inventory_headless_ui_free(&ui);
}
static void pending_surfaces_and_staleness(void) {
    ScummRuntime runtime={0};ObjectInventoryHeadlessUI ui={0};ui_init(&ui,7);
    ScummInventoryUiPlan p;
    runtime.user_state=0x40;
    assert(scumm_inventory_ui_plan(&runtime,NULL,0,2,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_PENDING_RENDERER);
    assert(p.needs&SCUMM_INVENTORY_UI_NEED_INVENTORY_RENDER);
    assert(ui.mouse_over_box==7&&ui.generation==0);
    runtime.user_state=0x20;runtime.verbs[1].id=8;int32_t vars[27]={0};vars[26]=8;
    assert(scumm_inventory_ui_plan(&runtime,vars,27,2,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_PENDING_RENDERER);
    assert(p.sentence_lookup_done&&p.sentence_verb_slot==1&&
      (p.needs&SCUMM_INVENTORY_UI_NEED_SENTENCE_RENDER));
    assert(ui.mouse_over_box==7&&ui.generation==0);
    runtime.user_state=0;vars[26]=65544;
    assert(scumm_inventory_ui_plan(&runtime,vars,27,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(p.sentence_verb_slot==0);
    vars[26]=8;
    assert(scumm_inventory_ui_apply(&runtime,vars,27,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_STALE);
    object_inventory_headless_ui_free(&ui);
}
static void invalid_and_missing_inputs(void) {
    ScummRuntime runtime={0};ObjectInventoryHeadlessUI ui={0};ui_init(&ui,-1);
    ScummInventoryUiPlan p;int32_t vars[27]={0};
    assert(scumm_inventory_ui_plan(&runtime,vars,26,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_NEEDS_CONTEXT);
    assert(p.needs&SCUMM_INVENTORY_UI_NEED_VARIABLES);
    assert(scumm_inventory_ui_plan(&runtime,vars,27,1,SCUMM_DIALECT_CLASSIC,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_READY);
    assert(scumm_inventory_ui_plan(&runtime,vars,27,2,SCUMM_DIALECT_NES,
      SCUMM_INVENTORY_UI_SCRIPT_EX,&ui,&p)==SCUMM_INVENTORY_UI_INVALID);
    object_inventory_headless_ui_free(&ui);
}
int main(void) {
    hidden_runinventory();versioned_ex_hidden_path();v0_ex_skips_sentence();
    pending_surfaces_and_staleness();invalid_and_missing_inputs();
    puts("inventory UI logic assertions passed");return 0;
}
