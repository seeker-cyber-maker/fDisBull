/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/source_view.h"
#include <assert.h>
#include <string.h>

int main(void)
{
 const uint8_t resource_bytes[]={0,1,2,3,4,5,6,7};
 ScummViewResource resource={.bytes=resource_bytes,.size=sizeof(resource_bytes),.id=4,.kind=2,.version=2};
 memset(resource.sha256,'a',64);resource.sha256[64]=0;
 ScummCodeView storage[2];ScummViewRegistry registry={.views=storage,.capacity=2};
 ScummCodeView first={.resource=&resource,.body_offset=2,.body_size=6,.entry_pc=3,.object_id=42,.entry_id=1,.source_kind=3};
 memset(first.body_sha256,'b',64);first.body_sha256[64]=0;
 uint32_t id=0,id2=0,flags=0;const uint8_t *bytes=NULL;
 assert(scumm_view_intern(&registry,&first,&id)&&id==1);
 assert(scumm_view_intern(&registry,&first,&id2)&&id2==id&&registry.count==1);
 /* Distinct entry in the same containing body shares bytes and permits a backedge. */
 ScummCodeView second=first;second.entry_pc=4;second.entry_id=2;
 assert(scumm_view_intern(&registry,&second,&id2)&&id2==2);
 assert(scumm_view_tb_flags(id,3,false,&flags)&&flags==11);
 assert(scumm_view_tb_flags(id2,3,true,&flags)&&flags==23);
 assert(!scumm_view_tb_flags(0,0,false,&flags));
 assert(!scumm_view_tb_flags(SCUMM_VIEW_ID_MAX+1,0,false,&flags));
 assert(scumm_view_read(scumm_view_get(&registry,id2),0,2,&bytes)&&bytes==resource_bytes+2);
 assert(scumm_view_read(scumm_view_get(&registry,id),3,1,&bytes)&&*bytes==5);
 assert(!scumm_view_read(&second,5,2,&bytes));
 ScummCodeView third=second;third.entry_id=3;
 assert(!scumm_view_intern(&registry,&third,&id2)&&registry.count==2);
 third.body_size=7;assert(!scumm_view_intern(&registry,&third,&id2));
 return 0;
}
