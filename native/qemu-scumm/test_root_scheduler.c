/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "scheduler.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

int main(void)
{
    ScummScheduler *scheduler = calloc(1, sizeof(*scheduler));
    assert(scheduler);
    assert(!scumm_sched_root_init(scheduler, 0));
    assert(scumm_sched_root_init(scheduler, 7));
    assert(scheduler->slots[1].script_id == 7);
    assert(scheduler->slots[1].status == SCUMM_SLOT_RUNNABLE);
    assert(scumm_sched_root_pass(scheduler));
    scumm_sched_root_boundary(scheduler, 3, 2, SCUMM_RUN_YIELD);
    assert(scheduler->slots[1].pc == 3);
    assert(scheduler->slots[1].retired == 2);
    assert(scheduler->slots[1].status == SCUMM_SLOT_RUNNABLE);
    assert(scumm_sched_root_pass(scheduler));
    scumm_sched_root_boundary(scheduler, 6, 4, SCUMM_RUN_RETURN);
    assert(scheduler->slots[1].status == SCUMM_SLOT_STOPPED);
    assert(!scumm_sched_root_pass(scheduler));
    assert(scumm_sched_root_init(scheduler, 7));
    scheduler->cycle = UINT64_MAX;
    assert(!scumm_sched_root_pass(scheduler));
    free(scheduler);
    puts("single root scheduler checks passed");
    return 0;
}
