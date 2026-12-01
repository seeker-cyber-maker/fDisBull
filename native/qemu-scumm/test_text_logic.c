/* Portable authored text fixtures; no target strings or display service. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "overlay/target/scumm/text_logic.h"
static TextLogicStatus scan(TextLogicRequest *q, TextLogicToken *tokens, size_t cap, TextLogicResult *r) {
    q->source.body_size=(uint32_t)q->size; return text_logic_scan(q,tokens,cap,r);
}
int main(void) {
    TextLogicRequest q={0}; TextLogicToken tokens[8],old_tokens[8]; TextLogicResult r={0},old;
    q.source.kind=2; memset(q.source.code_sha256,'a',64); q.bytes=(const uint8_t *)"A\x84\x00/B\x00"; q.size=6;
    q.version=2; q.dialect=TEXT_CLASSIC; q.format=TEXT_PARSE_STRING;
    assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_OK);
    assert(r.encoded_size==6 && r.next_pc==6 && r.token_count==4 && r.presentation_pending);
    assert(tokens[1].kind==TEXT_CONTROL && tokens[1].offset==1 && tokens[1].size==2 &&
           tokens[1].value==4 && tokens[1].argument_count==1 && tokens[1].argument==0 && tokens[1].append_space);
    q.version=0; q.bytes=(const uint8_t *)"\xC1/\x00"; q.size=3;
    assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_OK);
    assert(tokens[0].value=='A' && tokens[0].append_space && tokens[1].value==13);
    { const uint8_t code[]={0xff,4,0,7,'Z',0}; q.bytes=code; q.size=sizeof code; q.version=2; q.format=TEXT_RESOURCE_STRING;
      assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_OK);
      assert(tokens[0].kind==TEXT_CONTROL && tokens[0].size==4 && tokens[0].argument_count==2 &&
             tokens[0].argument==0 && tokens[0].argument2==7 && r.next_pc==6); }
    { const uint8_t shortbuf[]={0xff,4,0}; q.bytes=shortbuf; q.size=sizeof shortbuf;
      old=r; memcpy(old_tokens,tokens,sizeof tokens);
      assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_TRUNCATED);
      assert(memcmp(&r,&old,sizeof r)==0 && memcmp(tokens,old_tokens,sizeof tokens)==0); }
    { const uint8_t code[]={'A','B',0}; q.bytes=code; q.size=sizeof code;
      assert(scan(&q,tokens,1,&r)==TEXT_LOGIC_CAPACITY);
      q.dialect=TEXT_NES; assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_UNSUPPORTED); }
    { uint8_t longtext[513]; memset(longtext,'A',512); longtext[512]=0;
      q.bytes=longtext; q.size=sizeof longtext; q.dialect=TEXT_C64; q.format=TEXT_PARSE_STRING;
      assert(scan(&q,tokens,8,&r)==TEXT_LOGIC_CAPACITY); }
    puts("text logic: ok"); return 0;
}
