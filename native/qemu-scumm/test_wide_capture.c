/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/early.h"
#include <assert.h>
#include <stdlib.h>

int main(void)
{
 ScummTrace *trace=calloc(1,sizeof(*trace));
 ScummEvent *event=calloc(1,sizeof(*event));
 const uint8_t code[]={0};
 assert(trace && event);
 trace->mask=SCUMM_OBS_DISASM;trace->capacity=1;
 event->size=1;event->insn.count=SCUMM_ARG_MAX;
 for(unsigned n=0;n<SCUMM_ARG_MAX;n++){
  event->insn.arg[n].value=n;event->resolved[n]=100+n;
 }
 scumm_observe(trace,event,code);
 assert(trace->count==1 && trace->events[0].insn.count==SCUMM_ARG_MAX);
 for(unsigned n=0;n<SCUMM_ARG_MAX;n++){
  assert(trace->events[0].insn.arg[n].value==n);
  assert(trace->events[0].resolved[n]==100+n);
 }
 free(event);free(trace);return 0;
}
