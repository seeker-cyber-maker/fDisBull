"""An oversized server reply is recovered as data, without another guest action."""
from base64 import b64encode
import hashlib
import json

import pytest

from test_qemu_game_cli_native import _retained_reply


@pytest.mark.parametrize('fault', [None, 'digest', 'wrong-request', 'stale-page', 'missing', 'no-progress'])
def test_download_uses_only_the_recorded_artifact(fault):
    expected = {'runs': [{'id': 'one', 'metadata': 'x' * 17000}]}
    raw = json.dumps(dict(id=11 if fault == 'wrong-request' else 10, ok=True, result=expected)).encode()
    digest = hashlib.sha256(raw).hexdigest()
    artifact = dict(id='out-' + digest, sha256=digest, bytes=len(raw))
    response = dict(id=10, ok=True, result=dict(status='artifact_required', artifact=artifact,
                    retry_safe=False, execution=dict(returned=True, ok=True)))
    reads = []

    def request(method, **args):
        assert method == 'output-read' and args['artifact'] == artifact['id']
        start = args['offset']
        assert start not in reads and args['length'] == 8192
        reads.append(start)
        if fault == 'missing':
            return dict(ok=False, error='not found')
        part = raw[start:start+args['length']]
        end = start + len(part)
        if fault == 'digest':
            part = b'!' + part[1:]
        if fault == 'no-progress':
            part = b''
        page = dict(artifact, range_complete=True, eof=end == len(raw), next_offset=end,
                    offset=start, data_base64=b64encode(part).decode('ascii'))
        if fault == 'stale-page':
            page['offset'] += 1
        return dict(ok=True, result=page)

    if fault is None:
        assert _retained_reply(request, response) == expected
    else:
        with pytest.raises(AssertionError):
            _retained_reply(request, response)
    assert reads == ([0, 8192, 16384] if fault in (None, 'digest', 'wrong-request') else [0])
