"""Observe the two authored EMS patterns and their backing at stopped EXEC boundaries."""
import hashlib
import struct


# The first and third reports share a PC. Distinguish them by the guest's
# stage byte, even when the originally mapped page has returned.
STOPS = {1: 0x71234, 2: 0x71244, 3: 0x71234, 4: 0x71254}


def observe(debug, stage):
    registers = debug.registers()
    assert registers['cpu_mode'] == 'v86' and registers['address_state']['paging'] is True
    assert int(registers['linear_pc'], 16) == STOPS[stage]
    raw = bytes.fromhex(debug.memory(0x71200, length=12, space='virtual')['hex'])
    magic, phase, error, psp, handle, segment = struct.unpack('<4sBBHHH', raw)
    assert (magic, phase, error) == (b'EMS1', stage, 0)
    info = debug.dos_process_info()
    assert psp == info['psp_segment'] and not info['source_mapping']['live']
    frame = segment * 16
    assert 0xa0000 <= frame <= 0xf0000 and frame % 4096 == 0
    row = dict(stage=stage, psp=psp, handle=handle, frame=frame, pages=[], layers=[])
    if stage == 4:
        # INT 67h has released the handle. Its former window is no longer ours.
        return row

    seed = 0x2468 if stage % 2 else 0x1357
    expected = struct.pack('<8192H', *((seed + 257 * i) & 65535 for i in range(8192)))
    data = bytes.fromhex(debug.memory(frame, length=len(expected), space='virtual')['hex'])
    assert data == expected
    row['sha256'] = hashlib.sha256(data).hexdigest()
    for offset in range(0, len(data), 4096):
        mapping = debug.memory_translation(frame + offset, length=4096)
        layer = mapping['backing_layer']
        assert mapping['status'] == 'mapped' and mapping['page_size'] == 4096
        assert layer['bytes_verified'] and layer['run'] == debug.run_id and layer['length'] == 4096
        assert layer['epoch'] == info['capture_epoch']
        assert int(layer['linear_page'], 16) == frame + offset and layer['page_offset'] == 0
        assert int(layer['physical_page'], 16) == int(mapping['physical_address'], 16)
        assert bytes.fromhex(mapping['data_hex']) == data[offset:offset + 4096]
        row['pages'].append(layer['physical_page'])
        row['layers'].append(layer['id'])
    assert len(set(row['pages'])) == len(set(row['layers'])) == 4
    return row


def sequence(debug, stop, first, last, *, resume=False):
    result = []
    for stage in range(first, last + 1):
        if stage != first or not resume:
            stop(debug, STOPS[stage])
        result.append(observe(debug, stage))
    return result


def verify_continuation(original, restored, checkpoint_stage):
    """Require identical selected mappings and bytes under fresh layer identities."""
    assert checkpoint_stage in (1, 2)
    assert [r['stage'] for r in original] == [1, 2, 3, 4]
    assert [r['stage'] for r in restored] == list(range(checkpoint_stage, 5))
    first, other, again, released = original
    assert len({(r['psp'], r['handle'], r['frame']) for r in original}) == 1
    assert first['sha256'] == again['sha256'] != other['sha256']
    assert first['pages'] == again['pages'] and first['layers'] == again['layers']
    assert set(first['pages']).isdisjoint(other['pages'])
    assert set(first['layers']).isdisjoint(other['layers'])
    assert not released['pages'] and not released['layers']
    old_ids = {value for r in original for value in r['layers']}
    for before, after in zip(original[checkpoint_stage - 1:], restored, strict=True):
        assert dict(after, layers=before['layers']) == before
        assert len(after['layers']) == len(before['layers']) and old_ids.isdisjoint(after['layers'])
    if checkpoint_stage == 1:
        assert restored[0]['layers'] == restored[2]['layers']
    remapped, returned, _ = restored[-3:]
    assert set(remapped['layers']).isdisjoint(returned['layers'])
