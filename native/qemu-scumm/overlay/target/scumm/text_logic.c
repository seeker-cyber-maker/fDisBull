/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_logic.h"
/* Pinned ScummVM v2.9.0: script_v0.cpp:373-398; script_v2.cpp:368-397;
 * script.cpp:1532-1570; resource.cpp:1138-1180. Text parsing and verb/actor
 * resource string framing are distinct. No substitution or rendering here. */
static int hash_ok(const char *h) {
    if (h[64]) return 0;
    for (unsigned i=0;i<64;i++) if (!((h[i]>='0'&&h[i]<='9') || (h[i]>='a'&&h[i]<='f'))) return 0;
    return 1;
}
static int source_ok(const TextLogicSource *s) {
    return s->kind<=3 && hash_ok(s->code_sha256) &&
           (s->resource_sha256[0]?hash_ok(s->resource_sha256):s->kind==2) &&
           (uint64_t)s->body_offset+s->body_size<=UINT32_MAX;
}
TextLogicStatus text_logic_scan(const TextLogicRequest *q, TextLogicToken *tokens, size_t cap, TextLogicResult *out) {
    size_t end=0, count=0, expanded=0;
    if (!q || !out || !q->bytes || q->version>2 || (unsigned)q->dialect>TEXT_C64 ||
        (unsigned)q->format>TEXT_RESOURCE_STRING || q->size>65536 || q->start>=q->size ||
        (cap && !tokens) || !source_ok(&q->source) || q->source.body_size!=q->size ||
        q->instruction_pc>=q->size) return TEXT_LOGIC_INVALID;
    /* NES framing/presentation has independent platform-specific behavior. */
    if (q->dialect==TEXT_NES) return TEXT_LOGIC_UNSUPPORTED;
    for (unsigned pass=0;pass<2;pass++) {
        size_t pos=q->start, n=0, rendered=0;
        for (;;) {
            if (pos>=q->size) return TEXT_LOGIC_TRUNCATED;
            size_t at=pos; uint8_t raw=q->bytes[pos++], value=raw, arg=0, arg2=0, has=0, space=0;
            TextLogicTokenKind kind=TEXT_LITERAL;
            if (!raw) {end=pos; break;}
            if (q->format==TEXT_PARSE_STRING) {
                space=(raw&128)!=0; value=raw&127;
                if (q->version==0) { if (value=='/') value=13; rendered+=1+space; }
                else if (value<8) {
                    kind=TEXT_CONTROL; rendered+=2+space;
                    if (value>3) {if (pos>=q->size) return TEXT_LOGIC_TRUNCATED; arg=q->bytes[pos++]; has=1; rendered+=2;}
                } else rendered+=1+space;
            } else if (raw==255) {
                kind=TEXT_CONTROL;
                if (pos>=q->size) return TEXT_LOGIC_TRUNCATED;
                value=q->bytes[pos++];
                if (value!=1 && value!=2 && value!=3 && value!=8) {
                    if (q->size-pos<2) return TEXT_LOGIC_TRUNCATED;
                    arg=q->bytes[pos]; arg2=q->bytes[pos+1]; has=2; pos+=2;
                }
                rendered+=pos-at;
            } else rendered++;
            if (q->format==TEXT_PARSE_STRING && rendered>=512) return TEXT_LOGIC_CAPACITY;
            if (pass) tokens[n]=(TextLogicToken){kind,(uint32_t)at,(uint32_t)(pos-at),value,arg,arg2,has,space};
            n++;
        }
        if (!pass) {count=n; expanded=rendered; if (count>cap) return TEXT_LOGIC_CAPACITY;}
    }
    *out=(TextLogicResult){q->source,q->version,q->dialect,q->format,q->instruction_pc,(uint32_t)q->start,
                           (uint32_t)(end-q->start),(uint32_t)end,count,expanded,1};
    return TEXT_LOGIC_OK;
}
