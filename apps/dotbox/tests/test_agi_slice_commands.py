"""Exercise slice CLI and service contracts with a real control store."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from queue import Queue

import pytest

from dotbox import cli
from dotbox.agi_slice import LIMIT, build_slice, encode_slice, load_slice
from dotbox.backend import DOSBoxBackend
from dotbox.client import Client, ClientError
from dotbox.local_auth import LocalCredential
from dotbox.service import PlayService
from dotbox.store import ControlStore
from test_agi_links import decoded_pickup
from test_backend import Session


def test_cli_uses_authenticated_session_and_real_store_without_guest_input(tmp_path, monkeypatch, capsys):
    program = tmp_path / "DEMO.COM"
    program.write_bytes(b"\xcd\x20")
    native = Session()
    monkeypatch.setattr("dotbox.native_session.NativeSession", lambda *args, **kwargs: native)
    database = tmp_path / "control.db"
    config = {"project": database, "program": program, "game_dir": tmp_path, "executable": program}
    service = PlayService(
        lambda: DOSBoxBackend(config), tmp_path / "session",
        credential_factory=lambda: LocalCredential("dotbox-z-slice-test-"),
    )
    doc = build_slice(
        decoded_pickup(tmp_path / "resources"),
        program_sha256=hashlib.sha256(program.read_bytes()).hexdigest(), room=9,
    )
    data = encode_slice(doc)
    revision = "zslice-" + hashlib.sha256(data).hexdigest() + ".json"
    path = tmp_path / "slice.json"
    # White space belongs to the file limit. The canonical RPC can be smaller.
    path.write_bytes(data.ljust(LIMIT, b" "))
    lease = tmp_path / "lease.json"
    ready = Queue()
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(service.run, on_ready=ready.put)
        try:
            descriptor = ready.get(timeout=10)["descriptor"]
            assert cli.main(["status", "--session", descriptor]) == 0
            status = json.loads(capsys.readouterr().out)
            current = status["result"]
            assert current["owner"] == "harness"
            save = ["z-save", "--session", descriptor, "--lease", str(lease), "--definition", str(path)]
            info = ["z-info", revision, "--session", descriptor]
            lease.write_text(json.dumps({**current, "generation": current["generation"] - 1}))
            assert cli.main(save) == 1
            assert json.loads(capsys.readouterr().out)["error"]["code"] == "stale_generation"
            assert cli.main(info) == 1
            assert json.loads(capsys.readouterr().out)["error"]["message"] == "Unknown slice revision"

            # Only snapshot reads are expected while persisting or loading a slice.
            native.calls.clear()
            lease.write_text(json.dumps(status))
            assert cli.main(save) == 0
            assert json.loads(capsys.readouterr().out)["result"] == {"revision": revision}
            assert cli.main(info) == 0
            reply = json.loads(capsys.readouterr().out)
            assert reply["result"] == doc
            assert reply["session"]["owner"] == "harness"
            assert all(method in ("session.status", "input.control") and not params
                       for method, params in native.calls)

            client = Client(descriptor)
            with pytest.raises(ClientError, match="previously observed"):
                client.request("z-save", {"definition": doc})
            assert not client.request("z-info", {"revision": revision, "ignored": True})["ok"]
            assert not client.request("z-save", {"definition": doc, "parent": revision}, lease=current)["ok"]
            # A full-size, compact payload cannot also fit the authentication envelope.
            doc["actions"][0]["provenance"]["note"] = ""
            doc["actions"][0]["provenance"]["note"] = "x" * (LIMIT - len(encode_slice(doc)))
            path.write_bytes(encode_slice(doc))
            assert path.stat().st_size == LIMIT
            assert cli.main(save) == 1
            assert "Request exceeds byte limit" in json.loads(capsys.readouterr().err)["error"]
            del doc["actions"][0]["provenance"]["note"]
        finally:
            service.request_stop()
            running.result(timeout=10)
    with ControlStore(database) as store:
        assert load_slice(store, revision) == doc


@pytest.mark.parametrize("contents", [
    b" " * (LIMIT + 1), b"[1]", b"{", b'{"bad":NaN}', b'{"invalid":"slice"}',
    b'{"deep":' + b"[" * 10000 + b"0" + b"]" * 10000 + b"}",
], ids=["oversize", "array", "syntax", "nonfinite", "invalid-slice", "deep"])
def test_z_save_refuses_invalid_file_before_connecting(tmp_path, monkeypatch, capsys, contents):
    path = tmp_path / "slice.json"
    path.write_bytes(contents)
    monkeypatch.setattr(cli, "Client", lambda *_: pytest.fail("Invalid file reached the client"))
    assert cli.main(["z-save", "--definition", str(path), "--lease", "unused", "--session", "unused"]) == 1
    assert json.loads(capsys.readouterr().err)["ok"] is False


def test_z_save_rejects_special_files_and_requires_a_lease(tmp_path, capsys):
    path = tmp_path / "input-pipe"
    os.mkfifo(path)
    args = ["z-save", "--definition", str(path), "--session", "unused"]
    with pytest.raises(SystemExit) as missing:
        cli.main(args)
    assert missing.value.code == 2 and "--lease" in capsys.readouterr().err
    assert cli.main([*args, "--lease", "unused"]) == 1
    assert "regular JSON file" in json.loads(capsys.readouterr().err)["error"]
