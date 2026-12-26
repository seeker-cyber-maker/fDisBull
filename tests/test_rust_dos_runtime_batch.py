"""Offline observation checks with real binding, witness and scalar handling."""
import base64
from copy import deepcopy

import pytest

from fdisbull.runtime_observations import RuntimeObservationMixin, capture_observations


BASE = 0x12000
DATA = bytes.fromhex("ab cd fe 34 12 ff ff ff fc 80 01 56 78")


class Session(RuntimeObservationMixin):
    """Supply an owned pause and a tiny, explicit guest RAM window."""

    def __init__(self, mode="real", *, backend="rust-dos", space="linear"):
        self.backend_name = backend
        self.probe = object()
        self.closed = False
        self.run_id = "fixture"
        self.version = {"id": 3}
        self.runtime_load = 0x1000
        self.metadata = dict(source_sha256="1" * 64, version_sha256="2" * 64)
        self.context = dict(cpu_mode=mode, program="FIELDS.COM", ram_bytes=8 << 20,
                            paging_enabled=False, a20_enabled=True, code_bits=16, stack_bits=16,
                            cr0="0x00000000" if mode == "real" else "0x00000001",
                            cr3="0x00000000", cr4="0x00000000")
        self.data = bytearray(DATA)
        self.calls = []
        self.reads = []
        self.revision = 12
        self.bound = self.bind("row", space)
        self.reads.clear()

    def bind(self, name, space="linear"):
        return self.bind_runtime_memory(name, BASE, length=len(DATA), space=space,
                                        expected_hex="a0cd", mask_hex="f0ff", provenance="fixture")

    def _event(self, name, data):
        pass

    def _runtime_observation(self):
        return dict(state="paused", state_revision=self.revision, backend="rust-dos",
                    observed_stop=dict(stop_seq=12, icount=125, cs="1000", eip="00000100"),
                    observation_cpu_mode=self.context["cpu_mode"],
                    observation_address_context=self.context.copy())

    def _search_mapping(self, address, length, space, context):
        assert BASE <= address < address + length <= BASE + len(self.data)

    def _search_read(self, address, length, space):
        self.reads.append((address, length, space))
        start = address - BASE
        assert 0 <= start < start + length <= len(self.data)
        return bytes(self.data[start:start + length])

    def call(self, method, params=None):
        if method == "session.status":
            return {"state": "stopped"}
        if method == "state.get_registers":
            return {"cpu_mode": "real"}
        assert method == "memory.read"
        address = params["address"]
        raw = self._search_read(int(address["offset"], 16), params["length"], address["space"])
        return {"data_base64": base64.b64encode(raw).decode()}

    def status(self):
        return {"state": "paused"}

    def runtime_memory(self, binding, *, offset=0, length=16):
        self.calls.append((binding, offset, length))
        return super().runtime_memory(binding, offset=offset, length=length)


def field(offset, kind="u8", binding="row", **options):
    return {"runtime_memory": dict(binding=binding, offset=offset, type=kind, **options)}


PAIR = {"first": field(2), "second": field(3, "u16")}


@pytest.mark.parametrize("mode", ["real", "v86"])
@pytest.mark.parametrize("by_id", [False, True])
def test_one_witness_and_exact_extent_with_individual_scalar_receipts(mode, by_id):
    session = Session(mode)
    item = session.bound
    binding = item["id"] if by_id else item["name"]
    specs = {"delta": field(2, "i8", binding),
             "count": field(3, "u16", binding),
             "balance": field(5, "i32", binding, endian="big"),
             "flags": field(9, "u16", binding, endian="big")}
    original = deepcopy(specs)
    result = capture_observations(session, specs)
    assert specs == original
    assert result["complete"] and not result["errors"]
    assert result["values"] == dict(delta=-2, count=0x1234, balance=-4, flags=0x8001)
    assert result["context"]["status"] == result["context"]["end_status"]
    assert len(session.calls) == 1 and session.calls[0][1:] == (2, 9)
    assert session.reads == [(BASE, 2, "linear"), (BASE + 2, 9, "linear")]
    expected = [(2, "fe"), (3, "3412"), (5, "fffffffc"), (9, "8001")]
    for i, (capture, (offset, raw)) in enumerate(zip(result["captures"], expected, strict=True), 1):
        assert capture == dict(id=f"m{i}", binding=item["id"], name="row", offset=offset,
                               length=len(raw) // 2, hex=raw, identity=item["identity"],
                               witness_hex="abcd", expected_hex="a0cd", mask_hex="f0ff")


def test_default_zero_offset_and_exact_binding_end():
    session = Session()
    specs = {"tag": {"runtime_memory": {"binding": "row", "type": "u8"}},
             "body": field(1, "u64"), "tail": field(9, "u32", endian="big")}
    result = capture_observations(session, specs)
    assert result["complete"]
    assert result["values"] == dict(tag=0xAB, body=0xFCFFFFFF1234FECD, tail=0x80015678)
    assert [call[1:] for call in session.calls] == [(0, len(DATA))]


@pytest.mark.parametrize("specs, calls", [
    ({"one": field(2)}, [(2, 1)]),
    ({"a": field(2), "b": field(4)}, [(2, 1), (4, 1)]),
    ({"a": field(3), "b": field(2)}, [(3, 1), (2, 1)]),
    ({"a": field(2, "u16"), "b": field(3)}, [(2, 2), (3, 1)]),
    ({**PAIR, "state": {"status": "state"}}, [(2, 1), (3, 2)]),
    ({**PAIR, "gap": field(6)}, [(2, 1), (3, 2), (6, 1)]),
])
def test_non_batchable_lists_keep_individual_reads(specs, calls):
    session = Session()
    result = capture_observations(session, specs)
    assert result["complete"] and result["values"].keys() == specs.keys()
    assert [call[1:] for call in session.calls] == calls


def test_repeat_uses_existing_cache_and_decodes_each_reference():
    session = Session()
    result = capture_observations(session, {**PAIR, "signed": field(2, "i8"),
                                            "big": field(3, "u16", endian="big")})
    assert result["complete"]
    assert result["values"] == dict(first=254, second=0x1234, signed=-2, big=0x3412)
    assert len(result["captures"]) == 2
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 2)]


def test_distinct_bindings_for_same_address_are_independent():
    session = Session()
    other = session.bind("other")
    result = capture_observations(session, {"a": field(2), "b": field(3, binding="other")})
    assert result["complete"]
    assert [c["binding"] for c in result["captures"]] == [session.bound["id"], other["id"]]
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 1)]


@pytest.mark.parametrize("options", [
    {"backend": "dosbox"}, {"space": "physical"}, {"mode": "protected"},
])
def test_other_domains_do_not_combine(options):
    session = Session(**options)
    result = capture_observations(session, PAIR)
    assert result["complete"] and result["values"] == dict(first=254, second=0x1234)
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 2)]


def test_paged_linear_view_retains_individual_context_errors():
    session = Session("v86")
    session.context.update(paging_enabled=True, cr0="0x80000001")
    result = capture_observations(session, PAIR)
    assert not result["complete"] and not result["values"]
    assert result["errors"].keys() == PAIR.keys()
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 2)]
    assert not session.reads


def test_out_of_range_tail_does_not_hide_valid_first_value():
    session = Session()
    result = capture_observations(session, {"last": field(12), "outside": field(13)})
    assert not result["complete"] and result["values"] == {"last": 0x78}
    assert set(result["errors"]) == {"outside"}
    assert [call[1:] for call in session.calls] == [(12, 1), (13, 1)]


def test_changed_witness_rejects_whole_batch_without_a_second_attempt():
    session = Session()
    session.data[0] = 0
    result = capture_observations(session, PAIR)
    assert not result["complete"] and not result["values"] and result["errors"]
    assert [call[1:] for call in session.calls] == [(2, 3)]
    assert session.reads == [(BASE, 2, "linear")]


@pytest.mark.parametrize("fault", ["short", "long", "owner", "identity", "probe", "stop", "witness", "offset", "epoch"])
def test_invalid_combined_reply_or_changed_owner_is_incomplete_without_retry(fault):
    session = Session()
    read = session.runtime_memory

    def corrupt(*args, **kwargs):
        result = read(*args, **kwargs)
        if fault == "short":
            result["hex"] = result["hex"][:-2]
        elif fault == "long":
            result["hex"] += "00"
        elif fault == "owner":
            result["binding"] = "0" * 32
        elif fault == "identity":
            result["identity"]["run"] = "other-run"
        elif fault == "witness":
            result["witness_hex"] = "00cd"
        elif fault == "offset":
            result["offset"] += 1
        elif fault == "epoch":
            session._invalidate_runtime_bindings()
        elif fault == "probe":
            session.probe = object()
        else:
            session.revision += 1
        return result

    session.runtime_memory = corrupt
    result = capture_observations(session, PAIR)
    assert not result["complete"] and result["errors"]
    if fault != "stop":
        assert not result["values"]
        assert [p["id"] for p in result["captures"]] == ["m1", "m2"]
        assert all("error" in p and "hex" not in p for p in result["captures"])
    assert [call[1:] for call in session.calls] == [(2, 3)]

@pytest.mark.parametrize("key,value", [
    ("a20_enabled", None), ("ram_bytes", True), ("ram_bytes", 0), ("program", ""),
    ("program", "  "), ("cpu_mode", "v86"),
])
def test_incomplete_context_skips_grouped_read(key, value):
    session = Session()
    session.context[key] = value
    capture_observations(session, PAIR)
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 2)]


def test_same_binding_through_different_references_keeps_independent_receipts():
    session = Session()
    result = capture_observations(session, {"a": field(2), "b": field(3, binding=session.bound["id"])})
    assert result["complete"]
    assert [call[1:] for call in session.calls] == [(2, 1), (3, 1)]
