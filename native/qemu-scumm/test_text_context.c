/* Portable fixture: injected hash tests binding, not cryptographic strength. */
#include "overlay/target/scumm/text_context.h"
#include <assert.h>
#include <string.h>
static bool hash_bytes(const uint8_t *p,size_t n,char out[65],void *unused){(void)unused;unsigned x=0;for(size_t i=0;i<n;i++)x=(x+p[i])&15;memset(out,"0123456789abcdef"[x],64);out[64]=0;return true;}
int main(void){TextPrintContext c={.plain_conversion_profile=true,.enhancements_disabled=true,.translation_disabled=true};c.current.epoch=4;c.initial=c.current;
 uint8_t a[SCUMM_TEXT_SNAPSHOT_SIZE],b[SCUMM_TEXT_SNAPSHOT_SIZE];assert(text_context_snapshot_encode(&c,hash_bytes,0,a,sizeof a));
 c.current.charset[511]=1;assert(text_context_snapshot_encode(&c,hash_bytes,0,b,sizeof b)&&memcmp(a,b,sizeof a));
 c.current.has_source=true;c.current.source.kind=3;c.current.source.id=1;c.current.source.body_size=8;memset(c.current.source.code_sha256,'a',64);memset(c.current.source.resource_sha256,'b',64);c.current.instruction_pc=0;c.current.text_start=2;c.current.text_size=2;c.current.source_slot=2;c.current.source_slot_generation=3;
 assert(text_context_snapshot_encode(&c,hash_bytes,0,b,sizeof b));c.current.text_size=8;assert(!text_context_snapshot_encode(&c,hash_bytes,0,b,sizeof b));
 c.current.text_size=2;assert(text_context_reset(&c,5)&&c.current.generation==1&&c.current.epoch==5&&!c.current.has_source&&c.current.charset[511]==0);assert(!text_context_reset(&c,5));return 0;}
