"""Require identical product and core imports before a vendor guest is resumed."""
import json
import sys

from support.dos_guest_receiver import receive
from support.qemu_child_python import package_files


def _require_packages(packages):
    if packages != package_files():
        raise AssertionError('Vendor receiver imported different product or core packages')


def serve(resume):
    request = json.load(sys.stdin)
    _require_packages(request.get('packages'))
    result = resume(request['control'])
    print(json.dumps(dict(pid=result['pid'], packages=package_files(), result=result)))


def receive_vendor(script, control, record_property):
    reply = receive(script, dict(packages=package_files(), control=control))
    _require_packages(reply.get('packages'))
    assert reply['pid'] == reply['result']['pid']
    record_property('cold_receiver_imports', 'same fdisbull and fdisbull_core')
    return reply['result']
