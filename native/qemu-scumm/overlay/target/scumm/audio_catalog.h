/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_AUDIO_CATALOG_H
#define FDISBULL_AUDIO_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "audio_logic.h"
#include "full_resource_runtime.h"
/* CPU caller validates the catalog's game_hooks:none declaration and version/
 * dialect. Resource runtime must be the same authenticated catalog and epoch.
 * Admits logical queue only; provider/device state is never acknowledged. */
bool audio_catalog_admit(const QDict *audio_context,unsigned version,ActorLogicDialect dialect,
 uint64_t initial_epoch,size_t variable_count,bool game_hooks_disabled,const char catalog_sha256[65],
 const FullResourceRuntime *resources,AudioCatalogContext **out,Error **errp);
void audio_catalog_free(AudioCatalogContext *context);
#endif
