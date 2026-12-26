"""A native save cannot by itself identify the ordered execute-only overlay."""
from copy import deepcopy
import json
import os

import pytest

from test_rust_dos_layers import machine, start


pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
CODE = "9090 40 43 ebfe"


def _layers(d):
    return [d.layer_patch(name, "1000:0100", kind="execute", expected_hex="9090", data_hex=data)["layer"]
            for name, data in (("skip one", "eb01"), ("skip both", "eb02"))]


def _no_dispatch(*args, **kwargs):
    pytest.fail("Invalid layer metadata reached the native load")


def test_reordered_or_replaced_execute_layers_refused_before_native_load(tmp_path, monkeypatch):
    with machine(tmp_path, CODE) as p, start(p, tmp_path) as d:
        active = _layers(d)
        checkpoint = d._capture_native_checkpoint()
        d.layers([])
        before = d.status()
        with monkeypatch.context() as patch:
            patch.setattr(d.probe, "load_state", _no_dispatch)
            for altered in (active[::-1], active[:1], []):
                metadata = deepcopy(checkpoint["metadata"])
                metadata["layer_state"]["active"] = altered
                with pytest.raises(ValueError, match="layer"):
                    d._restore_native_checkpoint(dict(checkpoint, metadata=metadata))
            metadata = deepcopy(checkpoint["metadata"])
            del metadata["layer_state"]
            with pytest.raises(ValueError, match="layer"):
                d._restore_native_checkpoint(dict(checkpoint, metadata=metadata))

            # Simulate an ID resolving to a different valid definition.
            info = p.debug_layer_info
            patch.setattr(p, "debug_layer_info",
                          lambda key: dict(info(active[0]), id=key) if key == active[1] else info(key))
            with pytest.raises(ValueError, match="layer"):
                d._restore_native_checkpoint(checkpoint)
        assert d.status()["state_seq"] == before["state_seq"] and d.layers()["active"] == []
        result = d._restore_native_checkpoint(checkpoint)
        assert result["layer_binding"] == "matched"
        assert d.layers()["active"] == active
        assert d.memory("1000:0100", length=2)["hex"] == "9090"
        assert d.step()["native_steps"] == 0 and d.registers()["ip"] == "0104"


def test_legacy_experiment_checks_order_even_without_save_binding(tmp_path, monkeypatch):
    with machine(tmp_path, CODE) as p, start(p, tmp_path) as d:
        active = _layers(d)
        saved = d.save_experiment("branches", script={
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [{"op": "trace", "count": 2, "view": "layered"}]})
        artifact = saved["artifact"]
        state = p.debug_experiment_info(artifact)["checkpoint"]["artifact"]
        meta = p.debug_state_info(state)["metadata"]
        meta.pop("layer_binding", None)
        d.layers([])
        before = d.status()
        for ordered in (active[::-1], active):
            meta["layer_state"]["active"] = ordered
            with p.transaction(True):
                p.db.execute("UPDATE debug_artifacts SET metadata=? WHERE id=?", (json.dumps(meta), state))
            if ordered != active:
                with monkeypatch.context() as patch:
                    patch.setattr(d.probe, "load_state", _no_dispatch)
                    with pytest.raises(ValueError, match="layer"):
                        d.restore_experiment(artifact)
                assert d.status()["state_seq"] == before["state_seq"] and d.layers()["active"] == []
        restored = d.restore_experiment(artifact)
        assert restored["checkpoint"]["layer_binding"] == "legacy-unbound"
        assert d.layers()["active"] == active and d.code("1000:0100", length=2)["hex"] == "eb02"


def test_standalone_legacy_order_needs_an_independent_expectation(tmp_path, monkeypatch):
    with machine(tmp_path, CODE) as p, start(p, tmp_path) as d:
        active = _layers(d)
        state = d.save_state()["artifact"]
        metadata = p.debug_state_info(state)["metadata"]
        del metadata["layer_binding"]
        d.layers([])
        before = d.status()
        for order in [active[::-1], active]:
            metadata["layer_state"]["active"] = order
            with p.transaction(True):
                p.db.execute("UPDATE debug_artifacts SET metadata=? WHERE id=?", (json.dumps(metadata), state))
            with monkeypatch.context() as patch:
                patch.setattr(d.probe, "load_state", _no_dispatch)
                with pytest.raises(ValueError, match="expected_layers"):
                    d.load_state(state)
                if order != active:
                    with pytest.raises(ValueError, match="layer"):
                        d.load_state(state, expected_layers=active)
            assert d.status()["state_seq"] == before["state_seq"] and not d.layers()["active"]
        assert d.load_state(state, expected_layers=active)["layer_binding"] == "legacy-unbound"
        assert d.layers()["active"] == active and d.code("1000:0100", length=2)["hex"] == "eb02"


def test_empty_legacy_checkpoint_can_still_restore_without_an_order(tmp_path):
    with machine(tmp_path, CODE) as p, start(p, tmp_path) as d:
        checkpoint = d._capture_native_checkpoint()
        del checkpoint["metadata"]["layer_binding"]
        d.step()
        assert d._restore_native_checkpoint(checkpoint)["layer_binding"] == "legacy-unbound"
        assert d.registers()["ip"] == "0100" and not d.layers()["active"]
