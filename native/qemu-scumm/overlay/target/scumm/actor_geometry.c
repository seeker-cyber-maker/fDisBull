/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_geometry.h"
#include <string.h>
/* ScummVM v2.9.0 actor.cpp:1802-1889,1944-1976; boxes.cpp:638-647;
 * boxes.h:39-41. Implements v1/v2 byte-coordinate walkboxes, not v0's
 * border adjustment. Ties preserve the first box in reverse index order. */
static bool hash_ok(const char *h) {
    if (h[64]) return false;
    for(unsigned i=0;i<64;i++) if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f'))) return false;
    return true;
}
ActorGeometryStatus actor_geometry_is_player(unsigned version,uint16_t actor_id,
    const ActorGeometryPlayerContext *context,bool *out)
{
    if((version!=1&&version!=2)||!out)return ACTOR_GEOMETRY_INVALID;
    if(!context)return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
    if((unsigned)context->game>ACTOR_GAME_OTHER)return ACTOR_GEOMETRY_INVALID;
    if(version==1&&context->game==ACTOR_GAME_UNKNOWN)return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
    if(version==1&&context->game==ACTOR_GAME_MANIAC){
        if(!context->ego_known)return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
        *out=(int32_t)actor_id==context->ego;
    }else{
        if(!context->range_known)return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
        *out=context->range_first<=(int32_t)actor_id&&(int32_t)actor_id<=context->range_last;
    }
    return ACTOR_GEOMETRY_OK;
}
static bool nearest(const ActorGeometryBox *b,int x,int y,int *ox,int *oy,int *distance) {
    int xmin,xmax;
    if(y<b->uy){*oy=b->uy;xmin=b->ulx;xmax=b->urx;}
    else if(y>=b->ly){*oy=b->ly;xmin=b->llx;xmax=b->lrx;}
    else if(x>=b->ulx && x>=b->llx && x<b->urx && x<b->lrx){*oy=y;xmin=xmax=x;}
    else {
        *oy=y;int ul=b->ulx,ll=b->llx,ur=b->urx,lr=b->lrx,top=b->uy,bottom=b->ly,mid=0;
        unsigned steps=0;
        do {
            xmin=(ul+ll)/2;xmax=(ur+lr)/2;mid=(top+bottom)/2;
            if(mid<y){top=mid;ul=xmin;ur=xmax;}else if(mid>y){bottom=mid;ll=xmin;lr=xmax;}
            if(++steps>16)return false; /* fail closed on malformed/nonconvergent input */
        }while(mid!=y);
    }
    *ox=x<xmin?xmin:x>xmax?xmax:x;
    int dx=x-*ox,dy=y-*oy;if(dx<0)dx=-dx;if(dy<0)dy=-dy;dy/=4;
    *distance=dx<dy?(dx>>1)+dy:(dy>>1)+dx;
    return true;
}
ActorGeometryStatus actor_geometry_adjust(const ActorGeometryRequest *q,
    const ActorGeometryCatalog *c,ActorGeometryResult *out)
{
    if(!q||!c||!out||(q->version!=1&&q->version!=2)||q->dialect!=ACTOR_LOGIC_CLASSIC||
       q->source.kind>3 || !hash_ok(q->source.code_sha256) || !q->request_id ||
       (q->source.kind==3&&(!q->source.source_id||q->source.source_id>=(1u<<29)||!hash_ok(q->source.catalog_sha256))) ||
       !hash_ok(q->room_sha256)||!hash_ok(c->room_sha256)||strcmp(q->room_sha256,c->room_sha256)||
       q->room!=c->room||q->room_generation!=c->room_generation||q->box_count!=c->count||
       c->count>255||(c->count&&!c->boxes))return ACTOR_GEOMETRY_INVALID;
    for(size_t i=0;i<c->count;i++) {
        const ActorGeometryBox *b=&c->boxes[i];
        if(b->uy>b->ly||b->ulx>b->urx||b->llx>b->lrx)return ACTOR_GEOMETRY_INVALID;
        if((b->flags&0xa0)==0xa0&&!c->player_context_known)return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
    }
    int best=255,rx=q->input_x,ry=q->input_y;unsigned selected=255;
    for(size_t n=c->count;n>0;n--) {
        unsigned id=(unsigned)(n-1);const ActorGeometryBox *b=&c->boxes[id];
        if((b->flags&0x80)&&!((b->flags&0x20)&&!c->is_player))continue;
        int x,y,distance;if(!nearest(b,q->input_x,q->input_y,&x,&y,&distance))return ACTOR_GEOMETRY_INVALID;
        if(distance==0){rx=x;ry=y;selected=id;break;}
        if(distance<best){best=distance;rx=x;ry=y;selected=id;}
    }
    *out=(ActorGeometryResult){.request=*q,.x=(int16_t)rx,.y=(int16_t)ry,.box=(uint8_t)selected};
    return ACTOR_GEOMETRY_OK;
}
static ActorLogicStatus commit_catalog(ActorLogicState *state,const ActorGeometryCatalog *catalog,
                                       ActorLogicResult *out)
{
    ActorGeometryResult result;
    if(!state||!state->geometry_pending)return ACTOR_LOGIC_INVALID;
    ActorGeometryStatus status=actor_geometry_adjust(&state->geometry_request,catalog,&result);
    if(status==ACTOR_GEOMETRY_CONTEXT_REQUIRED)return ACTOR_LOGIC_PENDING;
    if(status!=ACTOR_GEOMETRY_OK)return ACTOR_LOGIC_INVALID;
    return actor_logic_resolve_geometry(state,&result.request,result.x,result.y,result.box,out);
}

ActorGeometryStatus actor_geometry_from_room(const ActorGeometryRequest *q,
    const uint8_t *room,size_t size,ActorGeometryVerifyRoom verify,void *context,
    const uint8_t *flags,size_t flag_count,const ActorGeometryPlayerContext *player,
    ActorGeometryBox *boxes,size_t capacity,
    ActorGeometryCatalog *out)
{
    if(!q||!room||!verify||!out||size<28||size>65535||!hash_ok(q->room_sha256)||
       (q->version!=1&&q->version!=2)||q->dialect!=ACTOR_LOGIC_CLASSIC||
       ((size_t)room[0]|((size_t)room[1]<<8))!=size||!verify(room,size,q->room_sha256,context))
        return ACTOR_GEOMETRY_INVALID;
    size_t offset=room[21];if(offset<28||offset>=size)return ACTOR_GEOMETRY_INVALID;
    size_t count=room[offset];if(count!=q->box_count)return ACTOR_GEOMETRY_INVALID;
    if(flag_count!=count||(count&&!flags))return ACTOR_GEOMETRY_CONTEXT_REQUIRED;
    size_t matrix=offset+1+count*8,matrix_size=count*(count+1);
    if(matrix>size||matrix_size>size-matrix)return ACTOR_GEOMETRY_INVALID;
    bool player_relevant=false,is_player=false;
    for(size_t i=0;i<count;i++){
        const uint8_t *b=room+offset+1+8*i;
        if(b[0]>b[1]||b[2]>b[3]||b[4]>b[5])return ACTOR_GEOMETRY_INVALID;
        if((flags[i]&0xa0)==0xa0)player_relevant=true;
    }
    if(player_relevant){
        ActorGeometryStatus status=actor_geometry_is_player(q->version,q->actor_id,player,&is_player);
        if(status!=ACTOR_GEOMETRY_OK)return status;
    }
    if(count){
        size_t prefix=room[matrix]==255;
        if(prefix+count>matrix_size)return ACTOR_GEOMETRY_INVALID;
        for(size_t i=0;i<count;i++){
            size_t row=prefix+count+room[matrix+prefix+i];
            if(row+count>matrix_size)return ACTOR_GEOMETRY_INVALID;
            for(size_t j=0;j<count;j++){
                unsigned value=room[matrix+row+j];int signed_value=value<128?(int)value:(int)value-256;
                if(signed_value>=(int)count)return ACTOR_GEOMETRY_INVALID;
            }
        }
    }
    if(count>capacity||(count&&!boxes))return ACTOR_GEOMETRY_CAPACITY;
    for(size_t i=0;i<count;i++){
        const uint8_t *b=room+offset+1+8*i;
        boxes[i]=(ActorGeometryBox){b[2],b[3],b[0],b[4],b[5],b[1],flags[i]};
    }
    ActorGeometryCatalog catalog={.room=q->room,.room_generation=q->room_generation,
        .boxes=boxes,.count=count,.player_context_known=player_relevant,.is_player=is_player};
    memcpy(catalog.room_sha256,q->room_sha256,65);*out=catalog;return ACTOR_GEOMETRY_OK;
}

ActorLogicStatus actor_geometry_commit_room(ActorLogicState *state,const uint8_t *room,size_t size,
    ActorGeometryVerifyRoom verify,void *context,const uint8_t *flags,size_t flag_count,
    const ActorGeometryPlayerContext *player,ActorLogicResult *out)
{
    if(!state||!state->geometry_pending)return ACTOR_LOGIC_INVALID;
    ActorGeometryBox boxes[255];ActorGeometryCatalog catalog;
    ActorGeometryStatus status=actor_geometry_from_room(&state->geometry_request,room,size,verify,context,
                                                       flags,flag_count,player,boxes,255,&catalog);
    if(status==ACTOR_GEOMETRY_CONTEXT_REQUIRED)return ACTOR_LOGIC_PENDING;
    if(status!=ACTOR_GEOMETRY_OK)return ACTOR_LOGIC_INVALID;
    return commit_catalog(state,&catalog,out);
}
