/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "tcg/tcg.h"
#include "cpu.h"
#include "exec/translator.h"
#include "exec/translation-block.h"
#include "exec/helper-proto.h"
#include "exec/helper-gen.h"
#include "tcg/tcg-op.h"
#define HELPER_H "helper.h"
#include "exec/helper-info.c.inc"
#undef HELPER_H
static void init(DisasContextBase *db,CPUState *cs){}
static void start(DisasContextBase *db,CPUState *cs){}
static void insn_start(DisasContextBase *db,CPUState *cs){tcg_gen_insn_start(db->pc_next);}
static void insn(DisasContextBase *db,CPUState *cs)
{
 ScummCPU *cpu=SCUMM_CPU(cs);ScummInsn decoded;
 uint32_t pc=cpu->env.full_mode ? db->pc_next - cpu->env.full_fetch_base : cpu->env.multiglobal ? (db->pc_next & 0xffffu) : db->pc_next;
 bool ok=cpu->env.full_mode ? scumm_decode_profile(cpu->env.version,cpu->env.dialect,scumm_active_code(cpu),cpu->env.code_size,pc,&decoded) :
                            scumm_decode(cpu->env.version,scumm_active_code(cpu),cpu->env.code_size,pc,&decoded);
 unsigned size=ok?decoded.size:1;
 if(ok && decoded.framing==S_FRAME_VALUE_DEPENDENT){
  uint32_t logical=cpu->env.full_mode ? db->pc_next - cpu->env.full_fetch_base : cpu->env.multiglobal?(db->pc_next & 0xffffu):db->pc_next;
  for(unsigned i=0;i<decoded.alt_count;i++)if(decoded.alt[i].size>size)size=decoded.alt[i].size;
  if(size>cpu->env.code_size-logical)size=cpu->env.code_size-logical;
 }
 /* The canonical decoder reads the immutable script copy. Register a prefix
  * with QEMU for TB page tracking and diagnostic disassembly. */
 /* Full views are immutable. QEMU tracks at most two code pages per TB;
  * one helper still decodes the complete source-bound instruction. */
 unsigned tracked=size;
 if(cpu->env.full_mode){
  unsigned page_limit=2u*TARGET_PAGE_SIZE-(db->pc_next & (TARGET_PAGE_SIZE-1));
  if(tracked>page_limit)tracked=page_limit;
 }
 for(unsigned n=0;n<tracked;n++) {
  translator_ldub(&cpu->env,db,db->pc_next+n);
 }
 /* Mode variants share canonical semantics. Mask zero emits no observer and
  * passes no capture buffer; SCENE-only scalar instructions do the same.
  * Mode is part of the TB key, so stopped changes reuse the correct variant. */
 unsigned mask=db->tb->flags&SCUMM_OBS_MASK;
 if(!(mask&SCUMM_OBS_DISASM)&&(!ok||!((db->tb->flags&4)?scumm_event3_scene_op(&decoded,cpu->env.full_mode,cpu->env.version):scumm_scene_op(decoded.op))))mask=0;
 gen_helper_scumm_step(tcg_env,tcg_constant_i32(mask));
 if(mask)gen_helper_scumm_observe(tcg_env);
 db->pc_next+=tracked;db->is_jmp=DISAS_TOO_MANY;
}
static void stop(DisasContextBase *db,CPUState *cs){tcg_gen_exit_tb(NULL,0);}
static const TranslatorOps ops={.init_disas_context=init,.tb_start=start,.insn_start=insn_start,
 .translate_insn=insn,.tb_stop=stop};
void scumm_tcg_init(void){}
void scumm_cpu_translate_code(CPUState *cs,TranslationBlock *tb,int *max_insns,vaddr pc,void *host_pc)
{DisasContextBase dc={0};translator_loop(cs,tb,max_insns,pc,host_pc,&ops,&dc);}
