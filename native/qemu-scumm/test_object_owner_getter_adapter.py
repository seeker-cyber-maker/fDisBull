"""Count-zero getter adapter: empty bytes are not table-presence evidence."""
from hashlib import sha256
import pytest
from test_object_owner_getter_native import bind_objects_input
from test_native import CheckFailure

def test_zero_getter_adapter():
    state=dict(catalog_sha256='a'*64,epoch=1,control_generation=2,retired=3,pc=4,view_id=1)
    packet=dict(schema='fdisbull-scumm-full-objects-1',catalog_sha256='a'*64,count=0,objects=[],object_table_sha256=sha256(b'').hexdigest(),epoch=1,control_generation=2,retired=3,pc=4,view_id=1)
    assert bind_objects_input({},state,packet) is None
    assert bind_objects_input({'object_table_count':0,'objects':[]},state,packet) is None
    with pytest.raises(CheckFailure):bind_objects_input({},state,{**packet,'retired':4})
    with pytest.raises(CheckFailure):bind_objects_input({},state,{**packet,'objects':[1]})
    with pytest.raises(CheckFailure):bind_objects_input({},state,{**packet,'object_table_sha256':'0'*64})
