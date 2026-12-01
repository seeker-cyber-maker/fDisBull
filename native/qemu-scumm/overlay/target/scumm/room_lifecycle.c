/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_lifecycle.h"
#include <limits.h>
#include <string.h>
/* Pinned ScummVM 38af1883 room.cpp:53-173; gfx.cpp:4434-4499;
 * gfx.h:262-266; palette.cpp:530-536. */
static bool hashok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static bool valid(const RoomOwnedState *s){return s&&s->room_resource>=0&&s->room_object_count>=0&&s->full_redraw<=1&&s->screen_effect_flag<=1&&s->shadow_present<=1&&s->do_effect<=1;}
bool room_owned_init(RoomOwnedContext *c,uint8_t version,uint8_t profile,const char hash[65],const ActorLogicState *a,const RoomOwnedState *initial,uint64_t epoch){
 if(!c||!a||!a->room_context_known||version<1||version>2||!((profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&initial&&initial->do_effect==0)||(profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&version==2))||!hashok(hash)||!valid(initial)||!epoch)return false;
 RoomOwnedContext next={.actors=a,.current=*initial,.initial=*initial,.epoch=epoch,.version=version,.profile=profile};memcpy(next.catalog_sha256,hash,65);*c=next;return true;
}
bool room_owned_reset(RoomOwnedContext *c,uint64_t epoch){if(!c||!c->actors||epoch<=c->epoch||c->generation==UINT64_MAX)return false;c->current=c->initial;c->epoch=epoch;c->generation++;return true;}
RoomOwnedStatus room_owned_plan_zero(const RoomOwnedContext *c,const RoomOwnedRequest *q,RoomOwnedVerify verify,void *opaque,RoomOwnedPlan *out){
 if(!c||c->profile!=ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK||!q||!out||!verify||!c->actors||!valid(&c->current)||!hashok(q->catalog_sha256)||!hashok(q->code_sha256)||!q->source_view_id||q->source_view_id>(UINT32_MAX>>3))return ROOM_OWNED_INVALID;
 if(q->epoch!=c->epoch||q->generation!=c->generation||strcmp(q->catalog_sha256,c->catalog_sha256)||!c->actors->room_context_known||q->actor_epoch!=c->actors->reset_epoch||q->room_generation!=c->actors->room_generation||q->expected_room!=c->actors->current_room||!verify(q,opaque))return ROOM_OWNED_STALE;
 if(c->generation==UINT64_MAX)return ROOM_OWNED_CAPACITY;
 RoomOwnedPlan p={.request=*q,.before=c->current,.after_fade=c->current,.after_palette=c->current,.after_room=c->current};
 if(!q->expected_room){p.same_room=1;p.after_room.full_redraw=1;*out=p;return ROOM_OWNED_OK;}
 if(c->current.screen_effect_flag&&c->current.switch_effect2)return ROOM_OWNED_NEEDS_FADE;
 if(c->current.palette_changed_counter==INT32_MAX)return ROOM_OWNED_CAPACITY;
 memset(p.after_fade.main_top,0,sizeof p.after_fade.main_top);memset(p.after_fade.main_bottom,0,sizeof p.after_fade.main_bottom);
 p.after_fade.screen_effect_flag=0;p.after_fade.new_effect=p.after_fade.switch_effect;
 p.after_palette=p.after_fade;
 for(unsigned i=0;i<256;i++){p.after_palette.room_palette[i]=(uint8_t)i;if(p.after_palette.shadow_present)p.after_palette.shadow_palette[i]=(uint8_t)i;}
 if(p.after_palette.palette_dirty_min>0)p.after_palette.palette_dirty_min=0;
 if(p.after_palette.palette_dirty_max<255)p.after_palette.palette_dirty_max=255;
 p.after_palette.palette_changed_counter++;
 p.after_room=p.after_palette;p.after_room.full_redraw=1;p.after_room.room_resource=0;p.after_room.entry_offset=0;p.after_room.exit_offset=0;p.after_room.room_object_count=0;
 p.borrowed_needs=ROOM_NEEDS_STOP_TALK|ROOM_NEEDS_MAIN_CAMERA_LAST|ROOM_NEEDS_EXIT_AND_SCRIPTS|ROOM_NEEDS_OBJECT_NAMES|ROOM_NEEDS_DRAW_QUEUE|ROOM_NEEDS_SENTENCE|ROOM_NEEDS_HIDE_ACTORS|ROOM_NEEDS_RESOURCE_AGING|ROOM_NEEDS_ROOM_VARIABLES|ROOM_NEEDS_LOCAL_OBJECT_CLEAR|ROOM_NEEDS_ROOM_BINDING;
 *out=p;return ROOM_OWNED_OK;
}
static void put32(uint8_t **p,uint32_t v){for(unsigned i=0;i<4;i++)*(*p)++=(uint8_t)(v>>(8*i));}
static void put64(uint8_t **p,uint64_t v){for(unsigned i=0;i<8;i++)*(*p)++=(uint8_t)(v>>(8*i));}
size_t room_owned_snapshot_size(const RoomOwnedContext *c){if(!c)return 0;if(c->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&c->version>=1&&c->version<=2)return ROOM_OWNED_SNAPSHOT_SIZE;if(c->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&c->version==2)return ROOM_OWNED_SNAPSHOT_V2_SIZE;return 0;}
bool room_owned_snapshot_encode_versioned(const RoomOwnedContext *c,uint8_t *out,size_t size){
 size_t expected=room_owned_snapshot_size(c);if(!expected||!out||size<expected||!valid(&c->current)||!hashok(c->catalog_sha256)||(c->profile==1&&c->current.do_effect))return false;
 uint8_t *p=out;memcpy(p,c->profile==1?"RMO1":"RMO2",4);p+=4;*p++=c->version;*p++=c->profile;put64(&p,c->epoch);put64(&p,c->generation);memcpy(p,c->catalog_sha256,64);p+=64;
 const RoomOwnedState *s=&c->current;put32(&p,(uint32_t)s->room_resource);put32(&p,(uint32_t)s->room_object_count);put32(&p,(uint32_t)s->palette_dirty_min);put32(&p,(uint32_t)s->palette_dirty_max);put32(&p,(uint32_t)s->palette_changed_counter);put32(&p,s->entry_offset);put32(&p,s->exit_offset);
 *p++=s->full_redraw;*p++=s->screen_effect_flag;*p++=s->new_effect;*p++=s->switch_effect;*p++=s->switch_effect2;*p++=s->shadow_present;
 memcpy(p,s->room_palette,256);p+=256;memcpy(p,s->shadow_palette,256);p+=256;
 for(unsigned i=0;i<ROOM_MAIN_DIRTY_COUNT;i++){*p++=(uint8_t)s->main_top[i];*p++=(uint8_t)(s->main_top[i]>>8);}
 for(unsigned i=0;i<ROOM_MAIN_DIRTY_COUNT;i++){*p++=(uint8_t)s->main_bottom[i];*p++=(uint8_t)(s->main_bottom[i]>>8);}
 if(c->profile==2)*p++=s->do_effect;
 return (size_t)(p-out)==expected;
}
bool room_owned_snapshot_encode(const RoomOwnedContext *c,uint8_t *out,size_t size){return c&&c->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&room_owned_snapshot_encode_versioned(c,out,size);}
RoomOwnedStatus room_amiga_fade_plan(const RoomOwnedContext *c,const RoomOwnedRequest *q,RoomOwnedVerify verify,void *opaque,RoomAmigaFadePlan *out){
 if(!c||c->profile!=ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC||c->version!=2||!q||!verify||!out||!c->actors||!valid(&c->current)||!hashok(q->catalog_sha256)||!hashok(q->code_sha256)||!q->source_view_id||q->source_view_id>(UINT32_MAX>>3))return ROOM_OWNED_INVALID;
 if(q->epoch!=c->epoch||q->generation!=c->generation||strcmp(q->catalog_sha256,c->catalog_sha256)||!c->actors->room_context_known||q->actor_epoch!=c->actors->reset_epoch||q->room_generation!=c->actors->room_generation||q->expected_room!=c->actors->current_room||!verify(q,opaque))return ROOM_OWNED_STALE;
 if(c->generation==UINT64_MAX)return ROOM_OWNED_CAPACITY;
 RoomAmigaFadePlan p={.request=*q,.before=c->current,.after=c->current};p.after.do_effect=0;p.after.screen_effect_flag=0;p.after.new_effect=p.after.switch_effect;*out=p;return ROOM_OWNED_OK;
}
