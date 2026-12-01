"""Typed source-ordered START scalar validation.

This checks individual changes. room_start_scene_composition binds the stopped
owners, continuation, and event history.
"""
from events3_composition import SceneInputError, integer

ORDER=(('dialog',1),('dialog',2),('dialog',5),('text_ui',1),('text_ui',2),('room',6),('room',7),('room',8))
RANGES={('dialog',1):(0,255,0),('dialog',2):(-32768,32767,1),('dialog',5):(0,1,0),
        ('text_ui',1):(-(1<<31),(1<<31)-1,1),('text_ui',2):(-(1<<31),(1<<31)-1,1),
        ('room',6):(0,1,0),('room',7):(0,1,0),('room',8):(0,255,0)}

def validate_start_changes(changes,catalog_sha256):
    if type(changes) is not list or type(catalog_sha256) is not str or len(catalog_sha256)!=64 or any(c not in '0123456789abcdef' for c in catalog_sha256):raise SceneInputError('invalid START changes')
    previous=-1
    for change in changes:
        if type(change) is not dict:raise SceneInputError('invalid START change')
        key=(change.get('domain'),change.get('field'))
        if type(key[1]) is not int or key not in RANGES:raise SceneInputError('invalid START field')
        position=ORDER.index(key);lo,hi,kind=RANGES[key]
        if (position<=previous or type(change.get('subject')) is not int or change['subject']!=0 or
            type(change.get('source_id')) is not int or change['source_id']!=0 or
            change.get('source_sha256')!=catalog_sha256 or type(change.get('value_kind')) is not int or
            change['value_kind']!=kind or not all(integer(change.get(k),lo,hi) for k in ('before','after')) or
            change['before']==change['after']):raise SceneInputError('invalid START change order or value')
        previous=position
    return changes
