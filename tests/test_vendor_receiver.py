"""A fresh vendor VM must use the same product imports as its original owner."""
import io
import json
import os
import sys

import pytest

from support import vendor_receiver
from support.qemu_child_python import package_files


def test_vendor_cold_receiver_matches_both_imports_and_preserves_payload(tmp_path):
    script = tmp_path / 'vendor_receiver_smoke.py'
    script.write_text("""import os
from support.vendor_receiver import serve
serve(lambda control: dict(pid=os.getpid(), state=control))
""")
    observations = []
    control = {'expected': [0, 1, 2]}
    result = vendor_receiver.receive_vendor(script, control, lambda *p: observations.append(p))
    assert result['pid'] != os.getpid() and result['state'] == control
    assert observations == [('cold_receiver_imports', 'same fdisbull and fdisbull_core')]


@pytest.mark.parametrize('package', ['fdisbull', 'fdisbull_core', None])
def test_origin_drift_refuses_before_resuming_or_reporting(monkeypatch, package):
    origins = package_files()
    if package:
        origins[package] += '.other'
    else:
        origins = None
    request = dict(packages=origins, control={})
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(request)))
    with pytest.raises(AssertionError, match='different product or core'):
        vendor_receiver.serve(lambda _: pytest.fail('recovery started'))
    monkeypatch.setattr(vendor_receiver, 'receive', lambda *a: dict(packages=origins))
    with pytest.raises(AssertionError, match='different product or core'):
        vendor_receiver.receive_vendor(__file__, {}, lambda *a: pytest.fail('accepted mismatched imports'))
