"""JSON discovery must still fit after combining the DOS backends."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from fdisbull.cli import METHODS, invoke, main, respond
from fdisbull.output_limits import DEFAULT_INLINE_BYTES


def test_catalog_fits_with_maximum_request_id_and_keeps_all_methods():
    reply = respond({"id": "a"*254, "method": "help"})
    assert reply["ok"]
    assert len(json.dumps(reply, separators=(",", ":")).encode()) + 1 <= DEFAULT_INLINE_BYTES
    entries = reply["result"]["methods"]
    assert entries == METHODS
    detailed = invoke("help", {"details": True})["methods"]
    assert detailed.keys() == METHODS.keys()
    assert all(detailed[key].startswith(text) for key, text in METHODS.items())
    assert "instruction retirement" in detailed["debug-step"]
    assert "qemu_disk_read_profile" in entries["debug-launch"]
    assert "native_extensions" in entries["debug-launch"]


@pytest.mark.parametrize("method", ["debug-launch", "debug-step", "debug-breakpoint", "debug-trace", "doctor"])
def test_full_method_description_round_trip(capsys, method):
    assert main(["methods", "--method", method]) == 0
    cli = json.loads(capsys.readouterr().out)
    wire = respond({"method":"help", "params":{"method":method}}, default_project="/absent")
    assert wire == cli
    detail = invoke("help", {"details":True})["methods"][method]
    assert wire["result"]["methods"] == {method: detail}
    assert detail.startswith(METHODS[method]) and detail != METHODS[method]


@pytest.mark.parametrize("params", [{"method":"absent"}, {"method":[]},
                                    {"method":"debug-step", "details":True},
                                    {"details":1}, {"unknown":True}])
def test_bad_selector_does_not_expand_to_whole_catalog(params):
    assert not respond({"method":"help", "params":params})["ok"]


def test_server_discovers_and_recovers_without_transport_or_decoder(tmp_path):
    import fdisbull
    root = Path(fdisbull.__file__).resolve().parent.parent
    requests = [{"method":"help", "params":{"method":"debug-step"}},
                {"method":"help", "params":{"method":"absent"}},
                {"method":"capabilities"}]
    # Only the selected package is on the import path and site packages are off.
    result = subprocess.run([sys.executable, "-S", "-m", "fdisbull", "serve"],
        input="".join(json.dumps(r)+"\n" for r in requests), cwd=tmp_path,
        env={**os.environ, "PYTHONPATH":str(root)}, text=True, capture_output=True,
        check=True, timeout=15)
    first, bad, last = map(json.loads, result.stdout.splitlines())
    assert first["result"]["methods"]["debug-step"].startswith(METHODS["debug-step"])
    assert not bad["ok"] and bad["error"]["type"] == "ValueError"
    assert last["result"]["discovery"]["targets_executed"] is False
