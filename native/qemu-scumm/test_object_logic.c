/* Authored portable tests; no game data or QEMU guest. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "overlay/target/scumm/object_logic.h"

int main(void) {
    uint8_t owners[4]={3,4,5,6}, states[4]={1,2,4,8};
    ObjectLogicTables tables={owners,states,4};
    ObjectLogicEntry entries[]={{1,1,OBJECT_LOGIC_FOREGROUND,true},
        {1,0,OBJECT_LOGIC_BACKGROUND,false},{2,0,OBJECT_LOGIC_ACTOR,false}};
    ObjectLogicCatalog catalog={entries,3}; ObjectLogicDelta delta={0}, prior;
    assert(object_logic_apply(0,1,&catalog,&tables,OBJECT_LOGIC_STATE,OBJECT_LOGIC_OR,8,&delta)==OBJECT_LOGIC_CHANGED);
    assert(states[1]==10 && delta.logical_id==1 && delta.table_index==1 && delta.before==2 && delta.after==10);
    assert(object_logic_apply(0,1,&catalog,&tables,OBJECT_LOGIC_STATE,OBJECT_LOGIC_OR,8,&delta)==OBJECT_LOGIC_UNCHANGED);
    assert(object_logic_apply(0,1,&catalog,&tables,OBJECT_LOGIC_STATE,OBJECT_LOGIC_CLEAR,2,&delta)==OBJECT_LOGIC_CHANGED);
    assert(states[1]==8 && delta.before==10 && delta.after==8);
    prior=delta;
    assert(object_logic_apply(0,0x101,&catalog,&tables,OBJECT_LOGIC_STATE,OBJECT_LOGIC_READ,0,&delta)==OBJECT_LOGIC_MISSING);
    assert(memcmp(&prior,&delta,sizeof delta)==0 && states[1]==8);
    assert(object_logic_apply(0,0x202,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,9,&delta)==OBJECT_LOGIC_MISSING);
    assert(object_logic_apply(0,0x301,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,9,&delta)==OBJECT_LOGIC_INVALID);
    assert(object_logic_apply(1,1,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,9,&delta)==OBJECT_LOGIC_INVALID);
    catalog.count=1;
    for (unsigned version=1;version<=2;version++) {
        assert(object_logic_apply(version,1,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,9,&delta)==
               (version==1?OBJECT_LOGIC_CHANGED:OBJECT_LOGIC_UNCHANGED));
        assert(owners[1]==9 && delta.logical_id==1 && delta.kind==OBJECT_LOGIC_FOREGROUND);
    }
    prior=delta;
    assert(object_logic_apply(2,1,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,256,&delta)==OBJECT_LOGIC_INVALID);
    assert(memcmp(&prior,&delta,sizeof delta)==0 && owners[1]==9);
    entries[0].table_index=3;
    assert(object_logic_apply(2,1,&catalog,&tables,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,1,&delta)==OBJECT_LOGIC_INVALID);
    assert(owners[1]==9 && owners[3]==6);
    entries[0].table_index=1; tables.state=NULL;
    assert(object_logic_apply(2,1,&catalog,&tables,OBJECT_LOGIC_STATE,OBJECT_LOGIC_READ,0,&delta)==OBJECT_LOGIC_MISSING);
    {
        uint8_t large_owner[259]={0}, large_state[259]={0};
        ObjectLogicTables large={large_owner,large_state,259};
        ObjectLogicEntry distinct[]={{258,258,OBJECT_LOGIC_FOREGROUND,true},
                                     {258,258,OBJECT_LOGIC_FOREGROUND,true}};
        ObjectLogicCatalog large_catalog={distinct,1};
        assert(object_logic_apply(2,258,&large_catalog,&large,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,255,&delta)==OBJECT_LOGIC_CHANGED);
        assert(large_owner[258]==255 && delta.logical_id==258);
        prior=delta; large_catalog.count=2;
        assert(object_logic_apply(2,258,&large_catalog,&large,OBJECT_LOGIC_OWNER,OBJECT_LOGIC_SET,0,&delta)==OBJECT_LOGIC_INVALID);
        assert(large_owner[258]==255 && memcmp(&prior,&delta,sizeof delta)==0);
    }
    puts("object logic: ok"); return 0;
}
