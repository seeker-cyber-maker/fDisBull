/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_V0_BITVARS_H
#define FDISBULL_V0_BITVARS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "early.h"
#define V0_BITS_BYTES 512u
#define V0_BITS_SNAPSHOT_SIZE (4u+1u+1u+8u+8u+64u+V0_BITS_BYTES)
typedef enum { V0_BITS_OK,V0_BITS_INVALID,V0_BITS_STALE,V0_BITS_SHIFT_PROFILE,V0_BITS_CAPACITY } V0BitsStatus;
typedef struct V0BitsContext {uint8_t initial[V0_BITS_BYTES],current[V0_BITS_BYTES];uint64_t epoch,generation;char catalog_sha256[65];} V0BitsContext;
typedef struct V0BitsRequest {ScummInsn insn;const uint8_t *code;size_t code_size;int32_t resolved[SCUMM_ARG_MAX];size_t resolved_count;uint64_t epoch,generation,slot_generation;uint32_t view_id;uint16_t slot;char catalog_sha256[65],code_sha256[65];} V0BitsRequest;
typedef bool (*V0BitsVerify)(const V0BitsRequest *,void *);
typedef struct V0BitsPlan {V0BitsRequest request;uint8_t before[V0_BITS_BYTES];uint8_t flag,mask,mod,old_byte,new_byte,result,is_set;} V0BitsPlan;
typedef struct V0BitsReset {uint8_t initial[V0_BITS_BYTES],before[V0_BITS_BYTES];uint64_t old_epoch,old_generation,new_epoch;char catalog_sha256[65];} V0BitsReset;
bool v0_bits_init(V0BitsContext *,const uint8_t initial[V0_BITS_BYTES],const char catalog_sha256[65],uint64_t epoch);
V0BitsStatus v0_bits_plan(const V0BitsContext *,const V0BitsRequest *,V0BitsVerify,void *,V0BitsPlan *);
V0BitsStatus v0_bits_ready(const V0BitsContext *,const V0BitsPlan *,V0BitsVerify,void *);
/* Caller must call ready immediately before applying under exclusive ownership. */
void v0_bits_apply(V0BitsContext *,const V0BitsPlan *);
V0BitsStatus v0_bits_reset_plan(const V0BitsContext *,uint64_t,V0BitsReset *);
bool v0_bits_reset_ready(const V0BitsContext *,const V0BitsReset *);
void v0_bits_reset_apply(V0BitsContext *,const V0BitsReset *);
bool v0_bits_snapshot_encode(const V0BitsContext *,uint8_t *,size_t);
#endif
