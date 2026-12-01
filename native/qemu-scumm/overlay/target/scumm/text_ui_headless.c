/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_ui_headless.h"
#include <limits.h>
#include <string.h>
static bool rect16(TextUIRect r){return r.left>=INT16_MIN&&r.left<=INT16_MAX&&r.top>=INT16_MIN&&r.top<=INT16_MAX&&r.right>=INT16_MIN&&r.right<=INT16_MAX&&r.bottom>=INT16_MIN&&r.bottom<=INT16_MAX;}
static bool eqrect(TextUIRect a,TextUIRect b){return a.left==b.left&&a.top==b.top&&a.right==b.right&&a.bottom==b.bottom;}
static bool eqstate(const TextUIState *a,const TextUIState *b){return a->epoch==b->epoch&&a->generation==b->generation&&a->has_mask==b->has_mask&&a->post_gui_mask==b->post_gui_mask&&a->first_char==b->first_char&&a->focus_active==b->focus_active&&a->text_screen==b->text_screen&&a->left==b->left&&a->top==b->top&&a->right==b->right&&a->next_left==b->next_left&&a->next_top==b->next_top&&eqrect(a->text_rect,b->text_rect)&&eqrect(a->focus,b->focus);}
TextUIStatus text_ui_plan(const TextUIState *s,const TextUIVirtualScreen *v,TextUIOperation op,int32_t a,int32_t b,int32_t c,TextUIPlan *out){
 if(!s||!out||!rect16(s->text_rect)||!rect16(s->focus))return TEXT_UI_INVALID;
 bool screen=(op==TEXT_UI_GLYPH);if(screen&&(!v||!v->tdirty||!v->bdirty||!v->strip_count||v->strip_count>TEXT_UI_MAX_STRIPS||v->height<=0))return TEXT_UI_INVALID;
 if(s->generation==UINT64_MAX)return TEXT_UI_CAPACITY;
 TextUIPlan p={0};p.before=*s;p.after=*s;if(screen){p.screen_id=v->id;p.strip_count=v->strip_count;p.screen_topline=v->topline;p.screen_height=v->height;}
 for(size_t i=0;i<p.strip_count;i++){if(v->tdirty[i]<0||v->tdirty[i]>v->height||v->bdirty[i]<0||v->bdirty[i]>v->height)return TEXT_UI_INVALID;p.before_top[i]=p.after_top[i]=v->tdirty[i];p.before_bottom[i]=p.after_bottom[i]=v->bdirty[i];}
 if(op==TEXT_UI_RESTORE_EMPTY){if(s->has_mask||s->post_gui_mask)return TEXT_UI_NEEDS_RESTORE;int64_t y=(int64_t)b+c;if(y<INT32_MIN||y>INT32_MAX)return TEXT_UI_CAPACITY;p.after.next_left=a;p.after.next_top=(int32_t)y;}
 else if(op==TEXT_UI_FOCUS_CLEAR){p.after.focus_active=false;}
 else if(op==TEXT_UI_FOCUS_SET){if(a<INT16_MIN+96||a>INT16_MAX-96||b<INT16_MIN+64||b>INT16_MAX-64)return TEXT_UI_CAPACITY;p.after.focus_active=true;p.after.focus=(TextUIRect){a-96,b-64,a+96,b+64};}
 else if(op==TEXT_UI_GLYPH){
  if(a<32||a>=127||a=='@'||b<0||c<0||b>INT16_MAX-8||c>INT16_MAX-8)return TEXT_UI_INVALID;
  if(c<v->topline||(int64_t)c+8>(int64_t)v->topline+v->height)return TEXT_UI_NEEDS_SCREEN;
  if((int64_t)b+8>(int64_t)s->right+1)return TEXT_UI_NEEDS_SCREEN;
  int32_t lp=b/8,rp=(b+8)/8,top=c-v->topline,bottom=top+8;if(lp>=v->strip_count)return TEXT_UI_NEEDS_SCREEN;if(rp>=v->strip_count)rp=v->strip_count-1;
  if(p.after.first_char){p.after.text_rect=(TextUIRect){b,c,b,c};p.after.first_char=false;}
  for(int32_t i=lp;i<=rp;i++){if(top<p.after_top[i])p.after_top[i]=top;if(bottom>p.after_bottom[i])p.after_bottom[i]=bottom;}
  p.after.has_mask=true;p.after.text_screen=v->id;p.after.left=b+8;p.after.top=c;
  if(p.after.text_rect.left>b)p.after.text_rect.left=b;if(p.after.text_rect.right<b+8)p.after.text_rect.right=b+8;if(p.after.text_rect.bottom<c+8)p.after.text_rect.bottom=c+8;
 }else if(op==TEXT_UI_ADVANCE){p.after.next_left=s->left;p.after.next_top=s->top;}else return TEXT_UI_INVALID;
 p.after.generation++;*out=p;return TEXT_UI_OK;
}
TextUIStatus text_ui_commit(TextUIState *s,TextUIVirtualScreen *v,const TextUIPlan *p){
 if(!s||!p||p->strip_count>TEXT_UI_MAX_STRIPS)return TEXT_UI_INVALID;
 if(p->strip_count&&(!v||!v->tdirty||!v->bdirty||v->strip_count!=p->strip_count||v->id!=p->screen_id||v->topline!=p->screen_topline||v->height!=p->screen_height))return TEXT_UI_INVALID;
 if(!eqstate(s,&p->before))return TEXT_UI_STALE;
 for(size_t i=0;i<p->strip_count;i++)if(v->tdirty[i]!=p->before_top[i]||v->bdirty[i]!=p->before_bottom[i])return TEXT_UI_STALE;
 for(size_t i=0;i<p->strip_count;i++){v->tdirty[i]=p->after_top[i];v->bdirty[i]=p->after_bottom[i];}*s=p->after;return TEXT_UI_OK;
}
TextUIStatus text_ui_reset(TextUIState *s,const TextUIState *initial,uint64_t epoch){if(!s||!initial||epoch<=s->epoch||s->generation==UINT64_MAX)return TEXT_UI_INVALID;uint64_t gen=s->generation+1;*s=*initial;s->epoch=epoch;s->generation=gen;return TEXT_UI_OK;}
