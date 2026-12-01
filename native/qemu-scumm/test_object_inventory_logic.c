/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_inventory_logic.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static OIObject local_objects[] = {
    {1,1,OI_FOREGROUND,true,false,false,true,0xA5,0xE5,0},
    {1,4,OI_FOREGROUND,true,false,false,true,0xA5,0xE5,0},
    {257,2,OI_FOREGROUND,true,false,false,true,0x40,0x23,0},
    {2,3,OI_FOREGROUND,false,false,true,true,0x01,0xFF,0},
    {5,5,OI_BACKGROUND,true,true,false,true,0x80,0xFF,0},
    {7,6,OI_ACTOR,true,false,false,false,0,0,0},
    {8,7,OI_FOREGROUND,true,true,false,true,0,0,0},
    {257,5,OI_FOREGROUND,true,false,false,false,0,0,0}
};
static OITableEntry table[] = {
    {1,true,true,true,0x0f,3}, {257,true,true,true,0x0f,0},
    {2,true,true,true,7,0}, {5,true,true,true,3,0}, {8,true,true,true,0x0f,0}
};
static int32_t inventory[10]={2};
static OIContext context(unsigned version) {
    local_objects[0]=(OIObject){1,1,OI_FOREGROUND,true,false,false,true,0xA5,0xE5,0};
    local_objects[1]=(OIObject){1,4,OI_FOREGROUND,true,false,false,true,0xA5,0xE5,0};
    local_objects[2]=(OIObject){257,2,OI_FOREGROUND,true,false,false,true,0x40,0x23,0};
    local_objects[3]=(OIObject){2,3,OI_FOREGROUND,false,false,true,true,0x01,0xFF,0};
    local_objects[4]=(OIObject){5,5,OI_BACKGROUND,true,true,false,true,0x80,0xFF,0};
    local_objects[5]=(OIObject){7,6,OI_ACTOR,true,false,false,false,0,0,0};
    local_objects[6]=(OIObject){8,7,OI_FOREGROUND,true,true,false,true,0,0,0};
    local_objects[7]=(OIObject){257,5,OI_FOREGROUND,true,false,false,false,0,0,0};
    table[0]=(OITableEntry){1,true,true,true,0x0f,3};table[1]=(OITableEntry){257,true,true,true,0x0f,0};
    table[2]=(OITableEntry){2,true,true,true,7,0};table[3]=(OITableEntry){5,true,true,true,3,0};
    table[4]=(OITableEntry){8,true,true,true,0x0f,0};
    memset(inventory,0,sizeof inventory);inventory[0]=2;
    OIContext c={0}; c.version=version;c.local_objects=local_objects;c.local_object_count=8;
    c.object_table=table;c.object_table_count=5;c.global_object_count=300;
    c.object_table_known=true;c.local_table_known=true;c.inventory_known=true;
    c.inventory_ids=inventory;c.inventory_slots=10;c.inventory_count=1;c.inventory_capacity=10;
    c.ego_owner_known=true;c.ego_owner=2;c.command_object=0x0105;return c;
}
static OIResult execute(OIContext *c,OIOperation op,int32_t id,int32_t secondary,bool nes) {
    OIRequest r={op,id,secondary,nes};OIResult out;(void)oi_execute(c,&r,&out);return out;
}
static OITableEntry *global(int32_t id){for(unsigned i=0;i<sizeof(table)/sizeof(table[0]);i++)if(table[i].id==id)return &table[i];return NULL;}
int main(void) {
    OIContext c=context(0);int32_t id=0;OIKind kind=OI_FOREGROUND;
    assert(oi_resolve_identity(&c,0,true,&id,&kind)==OI_OK&&id==0x0105&&kind==OI_BACKGROUND);
    assert(oi_resolve_identity(&c,0x0207,false,&id,&kind)==OI_OK&&kind==OI_ACTOR);
    assert(oi_resolve_identity(&c,0x0301,false,&id,&kind)==OI_INVALID);
    assert(oi_resolve_identity(&c,0x0105,false,&id,&kind)==OI_OK);
    OIResult r;assert(oi_where_is(&c,0x0105,&r)==OI_OK&&r.location==OI_FLOATING&&r.local_slot==5);
    c.global_object_count=4;assert(oi_where_is(&c,0x0105,&r)==OI_OK&&r.location==OI_FLOATING); /* v0 BG skips global-table bounds */
    c.global_object_count=300;
    assert(oi_where_is(&c,1,&r)==OI_OK&&r.location==OI_ROOM&&r.local_slot==4); /* highest duplicate slot */
    assert(oi_get_object_index(&c,1,&r)==OI_OK&&r.result_value==4);
    c=context(1);assert(oi_where_is(&c,257,&r)==OI_OK&&r.location==OI_ROOM&&r.local_slot==5);
    assert(oi_get_object_index(&c,257,&r)==OI_OK&&r.result_value==5);
    assert(oi_get_object_index(&c,2,&r)==OI_OK&&r.result_value==-1);
    assert(oi_resolve_identity(&c,65536,false,&id,&kind)==OI_OK&&id==65536);
    assert(oi_resolve_identity(&c,-1,false,&id,&kind)==OI_OK&&id==-1);
    assert(oi_get_object_index(&c,-1,&r)==OI_OK&&r.result_value==-1);
    assert(oi_get_object_index(&c,65536,&r)==OI_OK&&r.result_value==-1);
    assert(oi_where_is(&c,-1,&r)==OI_OK&&r.location==OI_NOT_FOUND);
    assert(oi_where_is(&c,65536,&r)==OI_OK&&r.location==OI_NOT_FOUND);
    OIRequest nes_noop={OI_SET_PREPOSITION,-1,-1,true};OIResult no_op;
    c.object_table_known=false;assert(oi_execute(&c,&nes_noop,&no_op)==OI_UNCHANGED);c.object_table_known=true;
    global(257)->owner=7;
    assert(oi_where_is(&c,257,&r)==OI_OK&&r.location==OI_NOT_FOUND); /* owner-table route precedes local scan */
    global(257)->owner=0x0f;
    local_objects[7].obcd_known=true;local_objects[7].preposition_byte=0x23;local_objects[7].class_bits=0x40;
    r=execute(&c,OI_GET_PREPOSITION,257,0,false);assert(r.status==OI_OK&&r.result_value==1);
    local_objects[7].obcd_known=false;r=execute(&c,OI_GET_PREPOSITION,257,0,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_OBCD)); /* highest local owns lookup even with absent bytes */
    local_objects[7].obcd_known=true;
    r=execute(&c,OI_SET_PREPOSITION,257,0x2b,false);assert(r.status==OI_OK&&r.has_preposition_delta&&r.preposition_before==0x23&&r.preposition_after==0x63);
    r=execute(&c,OI_SET_PREPOSITION,257,0x2b,true);assert(r.status==OI_UNCHANGED&&!r.has_preposition_delta);
    r=execute(&c,OI_CLASS_TEST,257,0x40,false);assert(r.status==OI_OK&&!r.branch_taken);
    r=execute(&c,OI_CLASS_TEST,257,0x41,false);assert(r.status==OI_OK&&r.branch_taken);
    r=execute(&c,OI_CLASS_TEST,257,257,false);assert(r.status==OI_OK&&r.branch_taken); /* signed32 mask is not truncated */
    OIObject route_rows[2]={{1,4,OI_FOREGROUND,true,false,false,true,0x40,0xe5,0},{1,0,OI_FOREGROUND,false,false,true,true,0x01,0,0}};
    OIContext route=context(2);route.local_objects=route_rows;route.local_object_count=2;inventory[0]=1;
    table[0].owner=7;r=execute(&route,OI_CLASS_TEST,1,0x40,false);assert(r.status==OI_OK&&r.branch_taken); /* non-room owner selects inventory copy */
    table[0].owner=0x0f;r=execute(&route,OI_CLASS_TEST,1,0x40,false);assert(r.status==OI_OK&&!r.branch_taken); /* room owner selects local OBCD */
    table[0].owner_known=false;r=execute(&route,OI_CLASS_TEST,1,0x40,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_OBJECT_TABLE));table[0].owner_known=true;table[0].owner=0x0f;
    inventory[0]=2;
    local_objects[2].local_present=false;local_objects[7].local_present=false;
    r=execute(&c,OI_GET_PREPOSITION,257,0,false);assert(r.status==OI_OK&&r.result_value==255);
    r=execute(&c,OI_CLASS_TEST,257,1,false);assert(r.status==OI_OK&&r.branch_taken); /* missing OBCD supplies false condition to jumpRelative */
    local_objects[2].local_present=true;local_objects[7].local_present=true;
    local_objects[0].local_present=false;local_objects[1].local_present=false;r=execute(&c,OI_CLASS_TEST,1,1,false);assert(r.status==OI_OK&&r.branch_taken); /* known absent room OBCD takes jump */
    local_objects[0].local_present=true;local_objects[1].local_present=true;
    r=execute(&c,OI_CLASS_TEST,300,1,false);assert(r.status==OI_INVALID); /* direct OBCD rejects unsafe out-of-range ID */
    c.inventory_known=false;r=execute(&c,OI_CLASS_TEST,2,1,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_INVENTORY));c.inventory_known=true;
    r=execute(&c,OI_CLASS_TEST,2,1,false);assert(r.status==OI_OK&&!r.branch_taken); /* inventory OBCD path */
    r=execute(&c,OI_GET_PREPOSITION,2,0,false);assert(r.status==OI_OK&&r.result_value==7);
    local_objects[2].local_slot=0;local_objects[7].local_slot=0;assert(oi_get_object_index(&c,257,&r)==OI_OK&&r.result_value==-1);local_objects[2].local_slot=2;local_objects[7].local_slot=5;
    c.object_table_known=false;assert(execute(&c,OI_PICKUP,999,0,false).status==OI_UNCHANGED);c.object_table_known=true;
    OIObject inventory_dups[2]={{2,0,OI_FOREGROUND,false,false,true,true,0x01,0x40,0},{2,0,OI_FOREGROUND,false,false,true,true,0x01,0x60,1}};
    int32_t inventory_dups_ids[2]={2,2};OIContext invctx=context(2);invctx.local_objects=inventory_dups;invctx.local_object_count=2;invctx.inventory_ids=inventory_dups_ids;invctx.inventory_slots=2;
    r=execute(&invctx,OI_GET_PREPOSITION,2,0,false);assert(r.status==OI_OK&&r.result_value==2); /* first matching inventory slot wins */
    inventory_dups[0].obcd_known=false;r=execute(&invctx,OI_GET_PREPOSITION,2,0,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_OBCD)); /* no fallback to later duplicate */

    c=context(0);r=execute(&c,OI_GET_OWNER,0,0,false);assert(r.status==OI_INVALID); /* v0 zero fallback keeps typed BG */
    c.command_object=5;local_objects[0].id=5;local_objects[0].kind=OI_FOREGROUND;global(5)->owner=3;
    c.local_table_known=false;r=execute(&c,OI_GET_OWNER,0,0,false);assert(r.status==OI_OK&&r.object_id==5&&r.result_value==3); /* getter reads table only */
    local_objects[0].id=1;local_objects[0].kind=OI_FOREGROUND;global(5)->owner=3;
    c=context(2);c.object_table_known=false;
    assert(execute(&c,OI_GET_OWNER,300,0,false).status==OI_INVALID);
    assert(execute(&c,OI_SET_OWNER,300,4,false).status==OI_INVALID); /* known out-of-table ID precedes sparse-table context */
    table[4]=(OITableEntry){0,true,true,true,7,0};c.object_table_known=true;
    r=execute(&c,OI_GET_OWNER,0,0,false);assert(r.status==OI_OK&&r.result_value==7); /* getOwner permits valid object zero */
    assert(execute(&c,OI_SET_OWNER,0,7,false).status==OI_INVALID); /* setOwnerOf asserts object > 0 */
    c=context(2);r=execute(&c,OI_SET_OWNER,257,9,false);assert(r.status==OI_OK&&r.has_owner_delta&&r.owner_before==0x0f&&r.owner_after==9&&r.redraw_inventory&&(r.needs&OI_NEED_GAME_HOOK));
    r=execute(&c,OI_SET_OWNER,1,0x0f,false);assert(r.status==OI_UNCHANGED&&!r.stop_object_script); /* assigning room owner is not clearOwnerOf */
    global(257)->owner=9;r=execute(&c,OI_SET_OWNER,257,0,false);assert(r.status==OI_OK&&(r.needs&OI_NEED_GAME_HOOK)&&(r.needs&OI_NEED_INVENTORY));global(257)->owner=0x0f;
    c.inventory_known=false;r=execute(&c,OI_SET_OWNER,2,0,false);assert(r.status==OI_NEEDS_CONTEXT&&!r.has_owner_delta&&(r.needs&OI_NEED_INVENTORY));
    c=context(2);r=execute(&c,OI_SET_OWNER,8,0,false);assert(r.status==OI_OK&&r.stop_object_script&&r.nuke_floating_object);
    OIObject cleanup_rows[2]={{8,0,OI_FOREGROUND,true,true,false,true,0,0,0},{8,7,OI_FOREGROUND,true,false,false,true,0,0,0}};
    OIContext cleanup=context(2);cleanup.local_objects=cleanup_rows;cleanup.local_object_count=2;
    r=execute(&cleanup,OI_SET_OWNER,8,0,false);assert(r.status==OI_OK&&r.nuke_floating_object); /* clear scans slot zero too */
    c=context(2);c.local_table_known=false;r=execute(&c,OI_CLASS_TEST,1,0x40,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_LOCAL_TABLE));
    r=execute(&c,OI_SET_OWNER,0,0,false);assert(r.status==OI_INVALID); /* source asserts object > 0 */

    c=context(2);r=execute(&c,OI_PICKUP,1,0,false);assert(r.status==OI_OK&&r.has_owner_delta&&r.owner_after==2&&r.has_state_delta&&r.state_after==(3|0x0a)&&r.redraw_inventory&&r.dirty_object_rect&&r.clear_draw_queue&&r.insert_inventory_entry&&r.has_inventory_slot&&r.inventory_slot==1);
    inventory[1]=1;global(1)->owner=2;r=execute(&c,OI_PICKUP,1,0,false);assert(r.status==OI_UNCHANGED);inventory[1]=0;global(1)->owner=0;
    c.inventory_count=c.inventory_capacity;for(unsigned i=0;i<10;i++)inventory[i]=(int32_t)(100+i);r=execute(&c,OI_PICKUP,1,0,false);assert(r.status==OI_CAPACITY);
    c=context(2);c.ego_owner_known=false;r=execute(&c,OI_PICKUP,1,0,false);assert(r.status==OI_NEEDS_CONTEXT&&(r.needs&OI_NEED_EGO)&&!r.has_owner_delta&&!r.has_state_delta);
    c=context(2);r=execute(&c,OI_PICKUP,300,0,false);assert(r.status==OI_UNCHANGED); /* local/global dependency absent */
    puts("object/inventory logic assertions passed");return 0;
}
