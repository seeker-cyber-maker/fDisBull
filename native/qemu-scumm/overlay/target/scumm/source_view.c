/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "source_view.h"
#include <string.h>

static bool digest_valid(const char digest[65])
{
 for(unsigned i=0;i<64;i++)
  if(!((digest[i]>='0'&&digest[i]<='9')||(digest[i]>='a'&&digest[i]<='f')))return false;
 return digest[64]=='\0';
}
static bool view_valid(const ScummCodeView *view)
{
 const ScummViewResource *r=view?view->resource:NULL;
 return r && r->bytes && r->size && view->body_size &&
        view->body_offset<=r->size && view->body_size<=r->size-view->body_offset &&
        view->entry_pc<view->body_size && digest_valid(r->sha256) &&
        digest_valid(view->body_sha256);
}
static bool view_equal(const ScummCodeView *a,const ScummCodeView *b)
{
 const ScummViewResource *x=a->resource,*y=b->resource;
 return x->kind==y->kind && x->id==y->id && x->version==y->version && x->dialect==y->dialect &&
        x->size==y->size && !strcmp(x->sha256,y->sha256) &&
        a->body_offset==b->body_offset && a->body_size==b->body_size &&
        a->entry_pc==b->entry_pc && a->object_id==b->object_id &&
        a->entry_id==b->entry_id && a->source_kind==b->source_kind &&
        a->object_kind==b->object_kind && !strcmp(a->body_sha256,b->body_sha256);
}
bool scumm_view_intern(ScummViewRegistry *registry,const ScummCodeView *view,uint32_t *id)
{
 if(!registry || !id || !view_valid(view) || registry->count>registry->capacity ||
    (registry->capacity && !registry->views))return false;
 for(uint32_t n=0;n<registry->count;n++){
  if(view_equal(&registry->views[n],view)){*id=n+1;return true;}
 }
 /* IDs are 1-based; the last index must not wrap to zero. */
 if(registry->count==registry->capacity || registry->count==SCUMM_VIEW_ID_MAX)return false;
 registry->views[registry->count]=*view;*id=++registry->count;return true;
}
bool scumm_view_tb_flags(uint32_t id,unsigned mask,bool events3,uint32_t *flags)
{
 if(!id || id>SCUMM_VIEW_ID_MAX || mask>3 || !flags)return false;
 *flags=(id<<3)|((uint32_t)events3<<2)|mask;return true;
}
const ScummCodeView *scumm_view_get(const ScummViewRegistry *registry,uint32_t id)
{
 if(!registry || !id || id>registry->count || !registry->views)return NULL;
 return &registry->views[id-1];
}
bool scumm_view_read(const ScummCodeView *view,uint32_t pc,size_t size,const uint8_t **bytes)
{
 if(!view_valid(view) || !bytes || pc>view->body_size || size>view->body_size-pc)return false;
 *bytes=view->resource->bytes+view->body_offset+pc;return true;
}
