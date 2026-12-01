"""Validate source-bound actor name spans and their independent snapshot."""
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def compose_actor_names(*,catalog_bytes,state,names,bank):
    def need(ok):
        if not ok:raise SceneInputError('invalid actor name snapshot')
    context=json.loads(catalog_bytes).get('actor_context');digest=sha256(catalog_bytes).hexdigest()
    need(type(context) is dict and context.get('names_enabled') is True and context.get('name_translation') is False and
         integer(context.get('actor_count'),1,256) and type(names) is dict and
         names.get('schema')=='fdisbull-scumm-full-actor-names-1' and
         names.get('catalog_sha256')==state.get('catalog_sha256')==bank.get('catalog_sha256')==digest and
         all(type(names.get(k)) is int and names[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')))
    rows=names.get('names');count=context['actor_count'];need(type(rows) is list and len(rows)==count)
    raw=bytearray(count.to_bytes(4,'little'));qualified=[]
    for index,row in enumerate(rows):
        need(type(row) is dict and type(row.get('id')) is int and row['id']==index and type(row.get('present')) is bool)
        if not row['present']:
            need(row.get('source') is None and all(type(row.get(k)) is int and row[k]==0
                 for k in ('instruction_pc','start','size')))
            raw+=bytes(161);qualified.append({'id':index,'present':False});continue
        source=row.get('source');need(type(source) is dict and integer(source.get('view_id'),1,(1<<29)-1))
        item=bank.get('sources',{}).get(('view',source['view_id']));need(type(item) is dict)
        code=item.get('code');need(type(code) is bytes and
            source.get('resource_kind')==item.get('resource_kind',0) and
            source.get('resource_id')==item.get('resource_id',0) and
            source.get('resource_sha256')==item.get('resource_sha256') and
            source.get('body_offset')==item.get('body_offset',0) and
            source.get('body_size')==len(code) and source.get('code_sha256')==sha256(code).hexdigest())
        pc,start,size=(row.get(k) for k in ('instruction_pc','start','size'))
        need(integer(pc,0,len(code)-1) and integer(start,0,len(code)-1) and integer(size,1,len(code)-start))
        # Verify the stored resource-string span, including its terminator.
        pos=start;end=start+size;terminated=False
        while pos<end:
            c=code[pos];pos+=1
            if c==0:terminated=True;break
            if c==255:
                need(pos<end);c=code[pos];pos+=1
                if c not in (1,2,3,8):need(pos+2<=end);pos+=2
        need(terminated and pos==end)
        fields=(source['view_id'],source['resource_kind'],source['resource_id'],source['body_offset'],
                source['body_size'],pc,start,size)
        need(all(integer(v,0,(1<<32)-1) for v in fields))
        raw+=b'\x01'+b''.join(v.to_bytes(4,'little') for v in fields)
        raw+=source['resource_sha256'].encode('ascii')+source['code_sha256'].encode('ascii')
        qualified.append({'id':index,'present':True,'source':source.copy(),'instruction_pc':pc,'start':start,'size':size})
    need(len(raw)==4+161*count)
    name_hash=sha256(raw).hexdigest()
    need(name_hash==names.get('actor_names_sha256')==state.get('actor_names_sha256'))
    return {'schema':'fdisbull-scumm-actor-name-snapshot-1','names':qualified,'actor_names_sha256':name_hash,
            'qualification':'current source-bound spans; presentation and history not established'}
