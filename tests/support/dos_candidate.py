"""Exercise the same three distributions in source and installed tests."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from fdisbull import dos_candidate_review, dos_migration


@pytest.fixture(scope='module', name='candidate_review')
def candidate_packages():
    root = Path(__file__).resolve().parents[2]
    package = Path(dos_migration.__file__).resolve().parent
    with pytest.MonkeyPatch.context() as patch:
        # Player is an independent package. Only add its source in source
        # tests. A staged installation must supply its own copy.
        if package == root / 'src/fdisbull':
            patch.syspath_prepend(str(root / 'player'))
        raw = (package / 'data/dos-default-review.json').read_bytes()
        assert sha256(raw).hexdigest() == dos_candidate_review.REPORT_SHA256
        yield json.loads(raw)
