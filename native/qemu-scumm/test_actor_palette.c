/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_palette.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    ActorLogicActor actors[2]={{0}};uint16_t tables[512]={0};
    ActorLogicState state={.actors=actors,.actor_count=2};
    ActorPaletteResult r=actor_palette_set(&state,2,1,255,-1,tables,512);
    assert(r.status==AP_CHANGED && r.index==255 && r.before==0 && r.after==65535);
    assert(!r.redraw_before && r.redraw_after && actors[1].need_redraw && tables[511]==65535);
    r=actor_palette_set(&state,2,1,255,-1,tables,512);
    assert(r.status==AP_UNCHANGED && r.redraw_before && r.redraw_after);
    actors[1].need_redraw=false;
    r=actor_palette_set(&state,2,1,255,-1,tables,512);
    assert(r.status==AP_CHANGED && r.before==r.after && actors[1].need_redraw);
    r=actor_palette_set(&state,1,1,233,258,tables,512);
    assert(r.index==1 && tables[257]==258 && tables[489]==0);
    uint16_t before[512];memcpy(before,tables,sizeof(tables));actors[1].need_redraw=false;
    assert(actor_palette_set(&state,2,1,256,3,tables,512).status==AP_BAD_INDEX);
    assert(actor_palette_set(&state,2,2,0,3,tables,512).status==AP_BAD_ACTOR);
    assert(actor_palette_set(&state,2,1,0,3,tables,511).status==AP_NEED_TABLE);
    assert(!actors[1].need_redraw && !memcmp(before,tables,sizeof(tables)));
    uint8_t snapshot[1028];assert(actor_palette_snapshot_size(2)==sizeof(snapshot));
    assert(!actor_palette_snapshot_encode(tables,2,snapshot,sizeof(snapshot)-1));
    assert(actor_palette_snapshot_encode(tables,2,snapshot,sizeof(snapshot)));
    assert(snapshot[0]==2 && snapshot[1]==0 && snapshot[4+257*2]==2 &&
           snapshot[5+257*2]==1 && snapshot[4+511*2]==255 && snapshot[5+511*2]==255);
    puts("actor palette tests passed");
}
