"""Read-only DOS debugger commands and per-VM ordered output.

The local DOS dispatcher holds the admitted VM lock. This buffer is separate
from the QEMU process log and is never included in a guest checkpoint.
"""
from collections import deque
import json
import re
import time

from .debug_errors import DebuggerError


COMMAND = 'debugger.execute_command'
READ = 'debug.output.read'
METHODS = (COMMAND, READ)
COMMANDS = ('HELP', 'CPU', 'PIC')
CAPACITY = 1024
_MAX_RECORD_BYTES = 16384
_MAX_PAGE_BYTES = 4 * 1024 * 1024
_HELP = ('Stopped QEMU DOS diagnostics\n'
         'HELP  List these three local queries\n'
         'CPU   Show the selected CPU registers and descriptor tables\n'
         'PIC   Show the interrupt controllers\n')


def _request(params):
    if set(params) - {'limit', 'cursor'} or type(params.get('limit')) is not int or not 1 <= params['limit'] < 2**32:
        raise ValueError('debug.output.read requires a positive unsigned 32-bit limit')
    cursor = params.get('cursor')
    if cursor is not None:
        if type(cursor) is not str or not re.fullmatch('out-[0-9]+', cursor):
            raise ValueError('Expected a null or out-N diagnostic cursor')
        digits = cursor[4:].lstrip('0') or '0'
        if len(digits) > 20 or int(digits) >= 2**64:
            raise ValueError('Diagnostic cursor exceeds the unsigned sequence range')
        cursor = int(digits)
    return cursor, params['limit']


def _page(records, cursor, limit):
    last = records[-1]['sequence'] if records else 0
    first = records[0]['sequence'] if records else 1
    if cursor is not None and not first - 1 <= cursor <= last:
        raise DebuggerError('CURSOR_EXPIRED: diagnostic output cursor is no longer available')
    output = []
    used = 0
    for item in records:
        if cursor is not None and item['sequence'] <= cursor:
            continue
        used += len(json.dumps(item)) + 2
        if len(output) >= limit or used > _MAX_PAGE_BYTES:
            break
        output.append(dict(item))
    more = output and output[-1]['sequence'] < last
    return dict(output=output, next_cursor=f"out-{output[-1]['sequence']}" if more else None)


def _diagnostic(reader, command):
    if command == 'HELP':
        return _HELP
    # Never pass the caller's command string to QEMU.
    operation = {'CPU': 'info registers', 'PIC': 'info pic'}[command]
    result = reader.qmp.call('human-monitor-command', {'command-line': operation})
    reader.check()
    if type(result) is not str or not result.strip() or len(result.encode()) > _MAX_RECORD_BYTES:
        raise DebuggerError('Invalid or oversized native diagnostic response')
    if command == 'CPU':
        if not re.search(r'\b(?:EIP|RIP)=[0-9a-fA-F]+\b', result):
            raise DebuggerError('Missing CPU instruction pointer in QEMU diagnostic')
        tables = re.findall(r'\bGDT\s*=\s*([0-9A-Fa-f]{1,16})\s+([0-9A-Fa-f]{1,8})\b', result)
        if len(tables) != 1 or int(tables[0][1], 16) > 0xffff:
            raise DebuggerError('Expected one bounded GDT in QEMU CPU diagnostic')
        # Preserve the monitor text and supply the existing DOS client's
        # GDT line using the numbers in that same response.
        base, limit = (int(v, 16) for v in tables[0])
        result += f'\nGDT base={base:08X} limit={limit:08X}\n'
    elif sorted(re.findall(r'(?im)^\s*pic([01]):.*\birr=[0-9a-f]{2}\b', result)) != ['0', '1']:
        raise DebuggerError('Expected both PIC controllers in QEMU diagnostic')
    if len(result.encode()) > _MAX_RECORD_BYTES:
        raise DebuggerError('Oversized DOS diagnostic record')
    return result


def diagnostic_rpc(session, method, params):
    if method == COMMAND:
        if (set(params) != {'command'} or type(params['command']) is not str
                or params['command'] not in COMMANDS):
            raise ValueError('Expected one stopped DOS diagnostic command from HELP, CPU or PIC')
    else:
        cursor, limit = _request(params)
    reader = session._dos_control_reader
    vm = reader.vm
    if type(vm.machine_configuration.get('cpus')) is not int or vm.machine_configuration['cpus'] != 1:
        raise ValueError('DOS diagnostics require a single selected vCPU')
    identity = vm.session_revision.snapshot()
    reader.stopped()
    records = getattr(vm, '_dos_diagnostic_records', None)
    if method == READ:
        reply = _page(records or (), cursor, limit)
    else:
        message = _diagnostic(reader, params['command'])
        # The DOSBox register parser does not define a QEMU HMP register
        # layout. Use the legacy unparsed branch and retain all text.
        reply = dict(accepted=True, raw_output=message, parse_status='failed', unparsed_output=message)
    reader.check()
    if vm.session_revision.snapshot() != identity:
        raise DebuggerError('DOS diagnostic session revision changed')
    if method == COMMAND:
        if records is None:
            records = vm._dos_diagnostic_records = deque(maxlen=CAPACITY)
        sequence = records[-1]['sequence'] + 1 if records else 1
        records.append(dict(sequence=sequence, timestamp=time.time_ns() // 1_000_000,
                            level='info', source='debugger.command', message=message))
    return dict(identity, **reply)
