"""Selection and typed text joins for cooperative DOS score blocks.

The guest owns control flow and accepts one response at its declared stop.
The common UIL interpreter can only propose output. Text preparation has no
host display, file, process or network effect.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import re
import struct
import uuid

from .common_uil import digest
from .uil_runtime import execute_program

FORMAT = 'fdisbull-dos-block-services-1'
MAGIC = b'FDBUIL1\0'
REQUEST = struct.Struct('<8sHHIHH')
REPLY = struct.Struct('<HHH80s')
SIZE = REQUEST.size + REPLY.size
ACTIONS = ('status', 'configure', 'begin', 'notify', 'join', 'commit', 'cancel', 'discard')
_COMMAND = {'original': 1, 'uil': 2, 'cancelled': 3}


def descriptor(data):
    if not SIZE < len(data) <= 0xff00:
        return None
    magic, offset, region, sequence, left, right = REQUEST.unpack_from(data, len(data) - SIZE)
    if (magic != MAGIC or not 0x100 <= offset < 0x100 + len(data) - SIZE
            or region or sequence or left or right or any(data[-REPLY.size:])):
        return None
    return offset


def profile(data):
    if descriptor(data) is None:
        return None
    return dict(format=FORMAT, method='debug-block-service', actions=list(ACTIONS),
                service='text.show', response_owner='guest', requires_stopped_com=True,
                restores_pending_host_requests=False)


def _word(value, minimum=0):
    return type(value) is int and minimum <= value <= 65535


def check_package(project, version, revision):
    if type(revision) is not str or not re.fullmatch(r'uil:[a-f0-9]{64}', revision):
        raise ValueError('Expected an immutable project UIL package ID')
    item = project.uil_package_info(revision, full=True)
    if item['version'] != version or item['id'] != revision:
        raise ValueError('Block package belongs to a different project version')
    package = item['document']['package']
    program = package['program']
    entry = program['functions'][program['entry']]
    if (program['imports'] or package['orchestration']['bindings']
            or set(program['capabilities']) - {'core.scalar@1', 'host.effects@1'}
            or len(program['functions']) != 1 or 'context' in package['orchestration']
            or any(variable != {'type': 'u16'} for variable in entry['variables'])
            or len(entry['inputs']) != 2 or len(entry['outputs']) != 1):
        raise ValueError('Block requires a standalone scalar UIL package with two u16 inputs and one u16 output')
    if any(resource['kind'] != 'text' for resource in package['presentation']['resources']):
        raise ValueError('Cooperative DOS blocks only prepare text resources')
    return package


def selection(project, version, entries, mask):
    """Each enabled region has a single highest-priority implementation."""
    if type(entries) is not list or not 1 <= len(entries) <= 32 or not _word(mask, 1):
        raise ValueError('Expected 1..32 block entries and a nonzero 16-bit mask')
    enabled, priorities = {}, set()
    for row in entries:
        keys = {'region', 'mask', 'priority', 'implementation'}
        if type(row) is not dict or row.get('implementation') not in ('original', 'uil'):
            raise ValueError('Block implementation must be original or uil')
        if row['implementation'] == 'uil':
            keys.add('package')
        if (set(row) != keys or not _word(row['region'], 1) or not _word(row['mask'], 1)
                or not _word(row['priority'])):
            raise ValueError('Invalid region, mask, priority or block fields')
        # A masked entry is still validated before taking ownership.
        if 'package' in row:
            check_package(project, version, row['package'])
        if mask & row['mask']:
            key = row['region'], row['priority']
            if key in priorities:
                raise ValueError('Ambiguous enabled priority for a DOS block region')
            priorities.add(key)
            current = enabled.get(row['region'])
            if current is None or row['priority'] > current['priority']:
                enabled[row['region']] = deepcopy(row)
    if not enabled:
        raise ValueError('No enabled DOS block implementation')
    return enabled


def _text(event):
    if event.get('service') != 'text.show' or event['resource']['kind'] != 'text':
        raise ValueError('Unsupported DOS block service')
    try:
        data = event['resource']['text'].encode('cp437')
    except UnicodeEncodeError as error:
        raise ValueError('DOS block text must be encodable as CP437') from error
    if not data or any(c < 32 or c == 127 for c in data):
        raise ValueError('DOS block text must contain only printable characters')
    return data


@dataclass
class Ticket:
    """An uncommitted response. No host service executes on a status read."""
    request: dict
    winner: dict
    score: int
    events: list
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    prepared: dict = field(default_factory=dict)
    joined: set = field(default_factory=set)

    def report(self):
        waiting = [event['id'] for event in self.events if event['id'] not in self.joined]
        return dict(ticket=self.id, request=deepcopy(self.request), selected=deepcopy(self.winner),
                    notifications=deepcopy(self.events), prepared=list(self.prepared),
                    remaining=waiting, state='pending_host' if waiting else 'ready')

    def notify(self, event_id):
        if type(event_id) is not str:
            raise ValueError('Unknown DOS block notification')
        item = next((e for e in self.events if e['id'] == event_id), None)
        if item is None:
            raise ValueError('Unknown DOS block notification')
        duplicate = event_id in self.prepared
        if not duplicate:
            self.prepared[event_id] = _text(item['event'])
        return dict(notification=event_id, duplicate=duplicate, prepared_bytes=len(self.prepared[event_id]))

    def join(self, event_ids):
        if (type(event_ids) is not list or not 1 <= len(event_ids) <= len(self.events)
                or any(type(i) is not str for i in event_ids)
                or len(set(event_ids)) != len(event_ids)
                or not set(event_ids) <= {e['id'] for e in self.events}):
            raise ValueError('Expected distinct notifications belonging to this block ticket')
        missing = [i for i in event_ids if i not in self.prepared]
        if not missing:
            self.joined.update(event_ids)
        return dict(joined=not missing, missing=missing)

    def response(self, cancel):
        if cancel:
            return 'cancelled', REPLY.pack(_COMMAND['cancelled'], 0, 0, b'')
        if self.report()['remaining']:
            raise ValueError('Join all pending text services before committing a DOS block')
        # Guest output order follows the immutable plan, never notification order.
        data = b''.join(self.prepared[entry['id']] for entry in self.events)
        implementation = self.winner['implementation']
        return implementation, REPLY.pack(_COMMAND[implementation], self.score, len(data), data)


def propose(project, version, request, winner):
    if winner['implementation'] == 'original':
        return Ticket(deepcopy(request), deepcopy(winner), 0, [])
    package = check_package(project, version, winner['package'])
    result = execute_program(package['program'], package['presentation'], package['orchestration'],
                             package['catalog'], inputs=request['inputs'], max_steps=4096)
    if result['status'] == 'complete':
        score, = result['outputs']
    elif result['status'] == 'pending_host':
        entry = package['program']['functions'][package['program']['entry']]
        score = result['proposed_state'][entry['outputs'][0]]
    else:
        raise ValueError('UIL refused this DOS block request')
    if not _word(score) or len(result['events']) > 16:
        raise ValueError('DOS block result exceeds its word or notification budget')
    if sum(len(_text(event)) for event in result['events']) > 80:
        raise ValueError('DOS block output exceeds 80 CP437 bytes')
    events = [dict(id=uuid.uuid4().hex, event=deepcopy(event), sha256=digest(event))
              for event in result['events']]
    return Ticket(deepcopy(request), deepcopy(winner), score, events)
