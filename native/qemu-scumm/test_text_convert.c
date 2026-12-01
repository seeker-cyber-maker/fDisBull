/* Authored bytes; source verification belongs to caller. */
#include "overlay/target/scumm/text_convert.h"
#include <assert.h>
#include <string.h>
int main(void){uint8_t before[512];memset(before,'X',sizeof before);TextConvertRequest q={0};TextConvertResult out,old;
 q.plain_conversion_profile=true;q.charset_before=before;q.text.version=2;q.text.dialect=TEXT_CLASSIC;q.text.format=TEXT_PARSE_STRING;q.text.source.kind=3;q.text.source.id=1;memset(q.text.source.code_sha256,'a',64);memset(q.text.source.resource_sha256,'b',64);
 const uint8_t code[]={'A',0x81,2,3,0};q.text.bytes=code;q.text.size=sizeof code;q.text.source.body_size=sizeof code;
 assert(text_convert_plan(&q,&out)==TC_READY);const uint8_t want[]={'A',255,1,' ',255,2,255,3,0,'X'};assert(!memcmp(out.charset,want,sizeof want));
 for(unsigned c=4;c<=6;c++){uint8_t input[]={'A',(uint8_t)c,0,0};q.text.bytes=input;q.text.size=sizeof input;q.text.source.body_size=sizeof input;memset(&out,0x5a,sizeof out);old=out;assert(text_convert_plan(&q,&out)==(TextConvertStatus)(TC_NEEDS_VARIABLE+c-4)&&!memcmp(&out,&old,sizeof out));}
 const uint8_t missing7[]={7,14,0};q.text.bytes=missing7;q.text.size=sizeof missing7;q.text.source.body_size=sizeof missing7;old=out;assert(text_convert_plan(&q,&out)==TC_NEEDS_VARIABLE&&!memcmp(&out,&old,sizeof out));
 int32_t vars[256]={0};const uint8_t indirect[]={0x84,14,0};q.text.bytes=indirect;q.text.size=sizeof indirect;q.text.source.body_size=sizeof indirect;q.variables=vars;q.variable_count=21;q.variable_generation=7;vars[14]=20;vars[20]=INT32_MIN;
 q.variable_count=65537;old=out;assert(text_convert_plan(&q,&out)==TC_INVALID&&!memcmp(&out,&old,sizeof out));q.variable_count=21;
 assert(text_convert_plan(&q,&out)==TC_READY&&out.variable_generation==7&&!memcmp(out.charset,"-2147483648 ",12)&&out.charset[12]==0&&out.charset[13]=='X');
 vars[14]=-1;old=out;assert(text_convert_plan(&q,&out)==TC_BAD_VARIABLE&&!memcmp(&out,&old,sizeof out));vars[14]=21;assert(text_convert_plan(&q,&out)==TC_BAD_VARIABLE);
 const uint8_t direct[]={4,8,0};vars[8]=65537;q.text.bytes=direct;q.text.size=sizeof direct;q.text.source.body_size=sizeof direct;
 assert(text_convert_plan(&q,&out)==TC_READY&&!memcmp(out.charset,"65537",5)&&out.charset[5]==0);
 const uint8_t string7[]={0x87,14,0};q.text.bytes=string7;q.text.size=sizeof string7;q.text.source.body_size=sizeof string7;q.variable_count=128;
 vars[14]=65;vars[15]=64;vars[16]=256;assert(text_convert_plan(&q,&out)==TC_READY&&out.charset[0]=='A'&&out.charset[1]==' '&&out.charset[2]==0&&out.charset[3]=='X');
 vars[14]=-255;vars[15]=-1;vars[16]=0;assert(text_convert_plan(&q,&out)==TC_READY&&out.charset[0]==1&&out.charset[1]==255&&out.charset[2]==' '&&out.charset[3]==0);
 vars[14]=65;q.variable_count=15;old=out;assert(text_convert_plan(&q,&out)==TC_BAD_VARIABLE&&!memcmp(&out,&old,sizeof out));q.variable_count=128;
 for(unsigned n=14;n<127;n++)vars[n]=65;vars[127]=0;const uint8_t overflow[]={7,14,7,14,7,14,7,14,7,14,0};q.text.bytes=overflow;q.text.size=sizeof overflow;q.text.source.body_size=sizeof overflow;old=out;assert(text_convert_plan(&q,&out)==TC_CAPACITY&&!memcmp(&out,&old,sizeof out));
 q.text.source.body_size=1;assert(text_convert_plan(&q,&out)==TC_INVALID&&!memcmp(&out,&old,sizeof out));
 q.text.bytes=direct;q.text.size=sizeof direct;q.text.source.body_size=sizeof direct;vars[8]=65537;
 q.text.version=1;assert(text_convert_plan(&q,&out)==TC_READY&&!memcmp(out.charset,"65537",5));q.variables=NULL;q.text.version=2;
 const uint8_t at[]={0xc0,'B',0};q.text.bytes=at;q.text.size=sizeof at;q.text.source.body_size=sizeof at;assert(text_convert_plan(&q,&out)==TC_READY&&out.charset[0]==' '&&out.charset[1]=='B'&&out.charset[2]==0&&out.charset[3]=='X');
 const uint8_t zero[]={0x80,'Z',0};q.text.version=0;q.text.bytes=zero;q.text.size=sizeof zero;q.text.source.body_size=sizeof zero;assert(text_convert_plan(&q,&out)==TC_READY&&out.charset[0]==0&&out.charset[1]=='X');
 q.plain_conversion_profile=false;old=out;assert(text_convert_plan(&q,&out)==TC_NEEDS_PROFILE&&!memcmp(&out,&old,sizeof out));return 0;}
