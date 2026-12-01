"""Host-only regression for the scheduler-bound room checkpoint adapter."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
import test_room_exec_views_native as driver
from full_actor_composition import actor_bytes, SceneInputError
from room_owned_rmo2 import encode_rmo2
from test_room_owned_rmo2 import fixture as base_fixture

class MockQMP:
    def __init__(self, packets): self.packets=packets
    def get(self, name): return json.dumps(self.packets[name])

def scheduler_fixture(monkeypatch):
    code,raw,state,actors,room=base_fixture();monkeypatch.setattr(driver,'ROOT',code)
    catalog=json.loads(raw);catalog.update(scheduler='v2-global-pass',root_script_id=1,resources=[])
    raw=json.dumps(catalog).encode();digest=sha256(raw).hexdigest();codehash=sha256(code).hexdigest()
    state.update(catalog_sha256=digest,active_script_id=1,active_code_sha256=codehash,active_size=len(code),resource_table_sha256=sha256(b'').hexdigest())
    actors.update(catalog_sha256=digest,current_room=0);actors['actor_state_sha256']=state['actor_state_sha256']=sha256(actor_bytes(actors)).hexdigest()
    room.update(catalog_sha256=digest,current_room=0,actor_state_sha256=actors['actor_state_sha256']);room['state']['do_effect']=1
    room['room_owned_sha256']=state['room_owned_sha256']=sha256(encode_rmo2(room['state'],2,3,2,digest)).hexdigest()
    resources={'schema':'fdisbull-scumm-full-resources-1','catalog_sha256':digest,'resources':[],
               'resource_table_sha256':state['resource_table_sha256'],**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id')}}
    return raw,{'scumm-full-state-json':state,'scumm-full-actors-json':actors,
                'scumm-full-room-owned-json':room,'scumm-full-resources-json':resources}

def test_scheduler_checkpoint_composes_and_rejects_mixed_packets(monkeypatch):
    raw,packets=scheduler_fixture(monkeypatch);result=driver.room_checkpoint(MockQMP(packets),raw)
    assert result['composed']['state']['do_effect']==1 and result['resources']['resources']==[]
    for name,key in (('scumm-full-resources-json','retired'),('scumm-full-room-owned-json','retired'),('scumm-full-actors-json','retired')):
        altered=deepcopy(packets);altered[name][key]+=1
        with pytest.raises(SceneInputError):driver.room_checkpoint(MockQMP(altered),raw)

@pytest.mark.parametrize('case',['both','exit_only','entry_only','absent','malformed','unavailable'])
def test_authored_resource_table_admission_invariants(tmp_path,case):
    path,room=driver.make_catalog(tmp_path,case);catalog=json.loads(path.read_bytes())
    assert catalog['scheduler']=='v2-global-pass' and catalog['root_script_id']==1
    tables=catalog['resource_context']['tables'];script=tables['script']
    assert script['bounds_known'] is True and script['count']==2 and catalog['root_script_id']<script['count']
    assert script['entries_complete'] is False and script['rows']==[]
    for table in tables.values():
        assert table['bounds_known'] is True and table['entries_complete'] is False
        assert all(type(row['id']) is int and 0<=row['id']<table['count'] for row in table['rows'])
    row=tables['room']['rows'][0]
    assert row['size']==len(room) and row['sha256']==sha256(room).hexdigest()
    if case=='unavailable':assert row['backing']=='unavailable' and 'path' not in row and row['initial_resident'] is False
    else:assert row['backing']=='available' and (tmp_path/row['path']).read_bytes()==room and row['initial_resident'] is True
