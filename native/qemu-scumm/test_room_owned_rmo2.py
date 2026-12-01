from copy import deepcopy
from hashlib import sha256
import json
import pytest
from room_owned_composition import room_owned_bytes, SceneInputError
from room_owned_rmo2 import PROFILE, FIELDS, encode_rmo2, compose_room_owned_rmo2
from test_room_owned_composition import fixture as old_fixture

def fixture(effect=0):
    code, raw, state, actors, room = old_fixture()
    catalog = json.loads(raw); ctx = catalog['room_context'];ctx['profile'] = PROFILE;ctx['do_effect'] = effect
    raw = json.dumps(catalog).encode(); digest = sha256(raw).hexdigest()
    state['catalog_sha256'] = actors['catalog_sha256'] = room['catalog_sha256'] = digest
    room['schema'] = 'fdisbull-scumm-full-room-owned-2';room['state']['do_effect'] = effect
    state['room_owned_sha256'] = room['room_owned_sha256'] = sha256(encode_rmo2(room['state'],2,3,2,digest)).hexdigest()
    return code, raw, state, actors, room

@pytest.mark.parametrize('effect',[0,1])
def test_compose_and_reject_tamper(effect):
    code,raw,state,actors,room=fixture(effect)
    def run(c=raw,s=state,a=actors,r=room):
        return compose_room_owned_rmo2(code=code,catalog_bytes=c,state=s,actors=a,room=r)
    result=run();assert result['state']==room['state'] and result['state']['main_top'][0]==65535
    for kind in ('effect','bool','length','digest','schema','checkpoint','negative_epoch','actor','room','profile','version'):
        c=raw;s=deepcopy(state);a=deepcopy(actors);r=deepcopy(room)
        if kind=='effect':r['state']['do_effect']^=1
        elif kind=='bool':r['state']['do_effect']=True
        elif kind=='length':r['state']['main_top'].pop()
        elif kind=='digest':r['room_owned_sha256']='0'*64
        elif kind=='schema':r['schema']='fdisbull-scumm-full-room-owned-1'
        elif kind=='checkpoint':r['pc']+=1
        elif kind=='negative_epoch':r['epoch']=s['epoch']=-1
        elif kind=='actor':a['actors'][1]['x']+=1
        elif kind=='room':r['current_room']+=1
        else:
            cat=json.loads(c)
            if kind=='profile':cat['room_context']['profile']='classic_dos_small_header_non_he_maniac_zak'
            else:cat['version']=True
            c=json.dumps(cat).encode();s['catalog_sha256']=a['catalog_sha256']=r['catalog_sha256']=sha256(c).hexdigest()
        with pytest.raises(SceneInputError):run(c,s,a,r)

def test_golden_layout_and_dos_identity():
    _,_,_,_,room=fixture();row=room['state'];old={k:row[k] for k in FIELDS};h='a'*64
    rmo1=room_owned_bytes(old,2,3,2,h);rmo2=encode_rmo2(row,2,3,2,h)
    assert len(rmo1)==956 and len(rmo2)==957
    assert rmo1[:6]==b'RMO1\x02\x01' and rmo2[:6]==b'RMO2\x02\x02'
    assert rmo1[6:]==rmo2[6:-1] and rmo2[-1]==0
    assert sha256(rmo2).hexdigest()=='f44c0af3b6829b90115cce7bce4395f21948c329dc43d7c27a664810343ee3c8'
