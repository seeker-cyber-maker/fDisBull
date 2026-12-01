/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_callsite.h"
#include "handler_registry.h"
#include <string.h>
bool object_cpu_validate_callsite(const ObjectContextCallsite *c,void *opaque)
{
 const ObjectCpuCallsite *live=opaque;ScummInsn i;int32_t object,selector;
 if(!c||!live||!live->full||!live->code||c->version!=live->version||c->dialect!=live->dialect||
    (c->operation!=OI_SET_PREPOSITION && c->operation!=OI_GET_PREPOSITION && c->operation!=OI_CLASS_TEST && c->operation!=OI_SET_OWNER && c->operation!=OI_PICKUP)||c->pc!=live->pc||c->view_id!=live->full->view_id||
    c->slot!=live->full->active_slot||c->slot_generation!=live->full->active_generation||
    !live->full->object_context||c->old_bundle!=live->full->object_context->old_bundle||c->object_epoch!=live->full->object_context->epoch||
    memcmp(c->catalog_sha256,live->catalog_sha256,65)||memcmp(c->code_sha256,live->full->active_code_sha256,65))return false;
 if(!scumm_full_decode(live->version,live->dialect,live->code,live->size,live->pc,live->full,&i)||i.next!=c->next_pc)return false;
 if(c->operation==OI_PICKUP){
  if(i.count!=1 || i.handler_id!=SCUMM_HANDLER_O2_PICKUPOBJECT || !scumm_full_resolve(live->version,live->full,&i.arg[0],&object))return false;
  selector=0;
 }else if(c->operation==OI_SET_OWNER){
  if(i.count!=2 || i.handler_id!=SCUMM_HANDLER_O2_SETOWNEROF || !scumm_full_resolve(live->version,live->full,&i.arg[0],&object) || !scumm_full_resolve(live->version,live->full,&i.arg[1],&selector))return false;
 }else if(i.count!=2)return false;
 else if(c->operation==OI_SET_PREPOSITION || c->operation==OI_CLASS_TEST){
  if(i.handler_id!=(c->operation==OI_CLASS_TEST?SCUMM_HANDLER_O2_IFCLASSOFIS:SCUMM_HANDLER_O2_SETOBJPREPOSITION) || !scumm_full_resolve(live->version,live->full,&i.arg[0],&object) || !scumm_full_resolve(live->version,live->full,&i.arg[1],&selector))return false;
 }else{
  if(i.handler_id!=SCUMM_HANDLER_O2_GETOBJPREPOSITION || i.arg[0].kind!=S_DEST || i.arg[0].value!=live->destination || !scumm_full_resolve(live->version,live->full,&i.arg[1],&object))return false;selector=0;
 }
 return c->resolved_id==object && c->resolved_secondary==selector;
}
