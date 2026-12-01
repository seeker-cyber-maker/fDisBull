"""Strict opt-in 16-bit costume snapshot, preserving the v1 consumer."""
from copy import deepcopy
from hashlib import sha256
import json
from full_actor_composition import actor_bytes,compose_full_actors,need
from events3_composition import integer

def actor_bytes_v2(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list,'invalid actor snapshot v2')
    low=deepcopy(snapshot);costumes=[]
    for row in low['actors']:
        need(type(row) is dict and integer(row.get('costume'),0,65535),'invalid full costume value')
        costumes.append(row['costume']);row['costume'] &= 255
    old=actor_bytes(low);out=bytearray(old[:12]);out[0]=2
    for i,costume in enumerate(costumes):
        record=old[12+40*i:12+40*(i+1)]
        out+=record[:18]+bytes((costume>>8,))+record[18:]
    return bytes(out)

def compose_full_actors_v2(*,code,catalog_bytes,state,actors,bank=None):
    catalog=json.loads(catalog_bytes)
    need(type(catalog.get('actor_context')) is dict and
         catalog['actor_context'].get('snapshot_version')==2 and
         type(catalog['actor_context'].get('snapshot_version')) is int and
         type(actors) is dict and actors.get('schema')=='fdisbull-scumm-full-actors-2',
         'actor snapshot v2 was not explicitly admitted')
    digest=sha256(actor_bytes_v2(actors)).hexdigest()
    need(state.get('actor_state_sha256')==actors.get('actor_state_sha256')==digest,
         'actor snapshot v2 digest mismatch')
    # Reuse the v1 checkpoint/source validator with an independently encoded
    # low-byte shadow; restore the full rows in the qualified output.
    shadow=deepcopy(actors);shadow['schema']='fdisbull-scumm-full-actors-1'
    for row in shadow['actors']:row['costume'] &= 255
    s=deepcopy(state);s['actor_state_sha256']=shadow['actor_state_sha256']=sha256(actor_bytes(shadow)).hexdigest()
    packet=compose_full_actors(code=code,catalog_bytes=catalog_bytes,state=s,actors=shadow,bank=bank)
    packet['schema']='fdisbull-scumm-full-actor-snapshot-2';packet['actors']=deepcopy(actors['actors'])
    return packet
