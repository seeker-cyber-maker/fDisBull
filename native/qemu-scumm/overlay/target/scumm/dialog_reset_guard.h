/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_DIALOG_RESET_GUARD_H
#define FDISBULL_DIALOG_RESET_GUARD_H
#include "dialog_context.h"
bool dialog_reset_guard(const DialogContext *,const AudioTalkState *,const AudioTalkState *,
                        const AudioHeadlessAdapter *,const AudioHeadlessNativeConfig *,
                        const FullResourceRuntime *,uint64_t);
#endif
