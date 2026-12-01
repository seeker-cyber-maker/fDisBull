/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "verb_authority.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static bool fake_digest(const uint8_t *p,size_t size,const char expected[65],void *opaque){(void)opaque;return size==2&&p[1]==0&&((p[0]=='A'&&expected[0]=='a')||(p[0]=='B'&&expected[0]=='b'));}
int main(int argc,char **argv){
 (void)argv;
 char h[65],ha[65],hb[65];memset(h,'c',64);h[64]=0;memset(ha,'a',64);ha[64]=0;memset(hb,'b',64);hb[64]=0;
 uint8_t root[]={'A',0},child[]={'B',0};ScummViewResource rs[2]={{.bytes=root,.size=2,.id=1,.version=2},{.bytes=child,.size=2,.id=2,.version=2}};memcpy(rs[0].sha256,ha,65);memcpy(rs[1].sha256,hb,65);
 ScummCodeView views[2]={{.resource=&rs[0],.body_size=2},{.resource=&rs[1],.body_size=2}};memcpy(views[0].body_sha256,ha,65);memcpy(views[1].body_sha256,hb,65);ScummViewRegistry registry={.views=views,.capacity=2,.count=2};
 ScummRuntime runtime={0};runtime.user_state=4;runtime.ui_revision=9;runtime.resources[0][0].available=1;ScummVerbProvenance prov={0},seedp={0};ScummVerb seed[SCUMM_VERBS]={0};seed[1].id=7;seed[1].mode=1;seed[1].name_size=1;seedp.names[1].valid=1;seedp.names[1].view_id=2;seedp.names[1].slot_generation=3;memcpy(seedp.names[1].code_sha256,hb,65);
 VerbAuthority authority;assert(verb_authority_init(&authority,&runtime,&prov,&registry,2,h,seed,&seedp,1,fake_digest,NULL));assert(runtime.enabled==0&&runtime.resources[0][0].available==1&&runtime.user_state==4&&runtime.ui_revision==9&&runtime.verbs[1].id==7&&prov.names[1].view_id==2);
 uint8_t first[VERB_AUTHORITY_SNAPSHOT_SIZE],second[VERB_AUTHORITY_SNAPSHOT_SIZE];assert(verb_authority_snapshot(&authority,first,sizeof first));size_t off=94+102;assert(!memcmp(first,"VBT1",4)&&first[off]==7&&first[off+23]==1&&first[off+25]==1&&first[off+26]==2&&first[off+30]==3&&first[off+38]=='b');if(argc>1){for(size_t k=0;k<sizeof first;k++)printf("%02x",first[k]);printf("\n");}
 runtime.verbs[1].id=8;assert(verb_authority_snapshot(&authority,second,sizeof second)&&memcmp(first,second,sizeof first));
 child[0]='X';assert(!verb_authority_reset(&authority,2,fake_digest,NULL)&&runtime.verbs[1].id==8&&authority.epoch==1);child[0]='B';VerbAuthorityResetPlan reset;assert(verb_authority_reset_prepare(&authority,2,fake_digest,NULL,&reset)&&verb_authority_reset_ready(&reset));authority.generation++;assert(!verb_authority_reset_ready(&reset));authority.generation--;assert(verb_authority_reset_ready(&reset));authority.initial[1].id++;assert(!verb_authority_reset_ready(&reset));authority.initial[1].id--;assert(verb_authority_reset_ready(&reset));memset(runtime.verbs,0,sizeof runtime.verbs);verb_authority_reset_apply(&reset);assert(runtime.verbs[1].id==7&&prov.names[1].view_id==2&&authority.generation==1&&runtime.user_state==4&&runtime.ui_revision==9);
 VerbAuthority untouched;memset(&untouched,0x5a,sizeof untouched);VerbAuthority old=untouched;seedp.names[1].view_id=1;assert(!verb_authority_init(&untouched,&runtime,&prov,&registry,2,h,seed,&seedp,3,fake_digest,NULL)&&!memcmp(&untouched,&old,sizeof old)&&runtime.verbs[1].id==7);
 seedp.names[1].view_id=2;seed[1].name_size=0;assert(!verb_authority_init(&untouched,&runtime,&prov,&registry,2,h,seed,&seedp,3,fake_digest,NULL));
 prov.names[2].code_sha256[0]='x';memset(second,0x5a,sizeof second);assert(!verb_authority_snapshot(&authority,second,sizeof second)&&second[0]==0x5a);
 return 0;
}
