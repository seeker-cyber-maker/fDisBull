"""Debug an MZ-hosted LE program (DOS/4GW style) from its flat LE project.

DOS starts the 16-bit stub. The extender then places the LE objects anywhere
in extended memory, so static addresses mean nothing until the loaded module
has been observed. ``le_map`` finds it with ``map_le_module`` and accepts it
only if the relocated fixups agree on one base for every referenced object.

The stub and the LE image can share numeric addresses (both often begin at
0x10000). Stub locations are therefore never reported as project addresses.
"""
import base64
import hashlib
import time

from .memory_search_runtime import _locked
from .rust_dos_backend import RustDOSSession
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_ram import ram_stop, read_ram, write_ram

_RAM = 0x100000, 0x1000000
_WITNESS = 32
_CHUNK = 1 << 20  # The server answers once per host frame, so scan in large reads.
_FLAT_REFUSAL = "needs a DOS paragraph mapping, which an LE program does not have"


def _spread(items):
    """Pick up to three different positions across an ordered list."""
    return [items[i] for i in sorted({0, (len(items) - 1) // 2, len(items) - 1})]


class RustDOSLESession(RustDOSSession):
    launch_formats = ("LE",)

    def __init__(self, project, executable, game_dir, **options):
        self._le_mapping = None
        self._le_stub = None
        super().__init__(project, executable, game_dir, **options)

    # The 16-bit stub, used only to qualify the DOS program entry.

    def _stub(self):
        if self._le_stub is None:
            from .dos import load_mz
            source = self.game_dir.joinpath(*self.guest_directory, self.project.meta["filename"]).read_bytes()
            if hashlib.sha256(source).hexdigest() != self.project.meta["source_sha256"]:
                raise ValueError("Game executable does not match the project source hash")
            if source[:2] != b"MZ":
                raise ValueError("A bare LE file has no DOS stub to launch")
            image = load_mz(source, allow_secondary=True)
            self._le_stub = source, image.metadata["dos"], bytes(image.regions[0].data)
        return self._le_stub

    def _launch_document(self):
        return self._stub()[1]

    def _launch_module(self, base, size):
        return self._stub()[2][:size]

    def _project_dos_address(self, address):
        return None

    # Placement of the loaded module.

    def _le(self):
        return self.project._document(self.version["id"])["le"]

    def _objects(self):
        regions = {region.start: region.data for region in self.project.regions(self.version["id"])}
        return {obj["index"]: dict(obj, data=regions[obj["virtual_address"]]) for obj in self._le()["objects"]}

    def _fixups(self):
        """Unique fixup writes, reread from the hash-checked source file."""
        if not hasattr(self, "_le_fixups"):
            from .le import load_le
            records = load_le(self._stub()[0]).metadata["le"]["fixups"]
            self._le_fixups = [f for f in records if f["duplicate_of"] is None]
        return self._le_fixups

    def _paused_flat_stop(self):
        stop = ram_stop(self, self._raw_status())
        if stop["address_context"]["paging_enabled"]:
            raise ValueError("LE mapping requires paging off; the extender's virtual memory manager is unsupported")
        return stop

    def le_map(self, *, required=True):
        """Locate the loaded LE objects in the paused guest and verify them."""
        from .serializer_discovery import map_le_module

        self._le_mapping = None
        stop = self._paused_flat_stop()
        end = min(_RAM[1], stop["address_context"]["ram_bytes"])
        live = b""
        if stop["address_context"]["a20_enabled"]:
            live = b"".join(read_ram(self, at, min(_CHUNK, end - at), "physical", stop=stop, limit=_CHUNK)
                            for at in range(_RAM[0], end, _CHUNK))
        found = dict(objects=[], issues=[]) if not live else map_le_module(
            lambda at, length: live[at - _RAM[0]:at - _RAM[0] + length],
            source_bytes=self._stub()[0], ranges=[[_RAM[0], end]])
        good = []
        for item in found["objects"]:
            for candidate in item["candidates"]:
                if candidate["status"] == "supported_candidate":
                    result = self._check_placement(item["object_index"], candidate, live)
                    if result["verified"]:
                        good.append(result)
        objects = self._objects()
        # Multiple executable objects may establish overlapping subsets of
        # the same placement. Conflicting assignments remain ambiguous.
        assignments = {(i, base) for a in good for i, base in a["bases"].items()}
        bases = dict(assignments)
        spans = sorted((base, base + objects[i]["virtual_size"]) for i, base in bases.items())
        ambiguous = len(bases) != len(assignments) or any(a[1] > b[0] for a, b in zip(spans, spans[1:]))
        verified_code = {a["index"] for a in good}
        if found["issues"] or ambiguous or self._le()["entry_object"] not in verified_code:
            if not required:
                return None
            reason = ("guest RAM could not be read completely" if found["issues"] else
                      "more than one loaded copy matches or their spans overlap" if ambiguous else
                      "the LE module is not completely loaded at this stop")
            raise ValueError("No verified LE placement: " + reason)
        self._le_mapping = dict(bases=bases, witnesses=[group for a in good for group in a["witnesses"]])
        metrics = ("matching_windows", "fixups_checked", "fixups_different",
                   "code_bytes_checked", "code_bytes_different")
        result = dict(format="fdisbull-le-placement-1", run=self.run_id, backend=self.backend_name,
                      verified=True, state_seq=stop["state_seq"],
                      objects=[dict(object=index, project_address=hex(objects[index]["virtual_address"]),
                                    runtime_address=hex(base), size=objects[index]["virtual_size"],
                                    executable=objects[index]["executable"])
                               for index, base in sorted(bases.items())],
                      unplaced_objects=sorted(set(objects) - set(bases)),
                      entry=dict(project_address=hex(self._le()["declared_entrypoint"]),
                                 runtime_address=hex(self._to_runtime(self._le()["declared_entrypoint"], 1))),
                      evidence={k: sum(a[k] for a in good) for k in metrics})
        self._event("le-map", result)
        return result

    def _check_placement(self, index, candidate, live):
        """Relocate the original object at the candidate base and compare it."""
        objects = self._objects()
        obj, base = objects[index], candidate["live_base"]
        at = base - _RAM[0]
        actual = live[at:at + obj["virtual_size"]]
        result = dict(verified=False, bases={index: base}, matching_windows=candidate["matching_windows"])
        if at < 0 or len(actual) != obj["virtual_size"]:
            return result
        votes, checked = {}, 0
        fixups = [f for f in self._fixups() if f["source_object"] == index]
        for fixup in fixups:
            value = int.from_bytes(actual[fixup["source_offset"]:fixup["source_offset"] + 4], "little")
            target = (value - fixup["target_offset"]) & 0xFFFFFFFF
            tally = votes.setdefault(fixup["target_object"], {})
            tally[target] = tally.get(target, 0) + 1
            checked += 1
        different = 0
        for target, tally in votes.items():
            where, count = max(tally.items(), key=lambda pair: pair[1])
            different += sum(tally.values()) - count
            # A program may patch a few of its own operands. The rest must
            # still name a single base, including this object's own base.
            if (count < 2 or count * 10 < sum(tally.values()) * 9
                    or target == index and where != base
                    or not _RAM[0] <= where <= _RAM[0] + len(live) - objects[target]["virtual_size"]):
                return result
            result["bases"][target] = where
        spans = sorted((where, where + objects[i]["virtual_size"]) for i, where in result["bases"].items())
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
            return result
        expected = bytearray(obj["data"])
        operands = {}
        for fixup in fixups:
            value = (result["bases"][fixup["target_object"]] + fixup["target_offset"]) & 0xFFFFFFFF
            p = fixup["source_offset"]
            encoded = value.to_bytes(4, "little")
            expected[p:p + 4] = encoded
            if actual[p:p + 4] == encoded:
                operands.setdefault(fixup["target_object"], []).append((base + p, encoded))
        size = changed = 0
        for mapping in self._file_mappings():
            p = mapping["virtual_address"] - obj["virtual_address"]
            if 0 <= p < obj["virtual_size"]:
                end = p + mapping["file_size"]
                size += end - p
                changed += sum(a != b for a, b in zip(actual[p:end], expected[p:end]))
        if not checked or not size or changed * 50 > size:
            return result
        # Three spread windows identify this loaded copy at later stops.
        windows = [w for w in candidate["evidence"]
                   if actual[w["object_offset"]:w["object_offset"] + _WITNESS]
                   == expected[w["object_offset"]:w["object_offset"] + _WITNESS]]
        if not windows:
            return result
        picks = _spread(sorted({w["object_offset"] for w in windows}))
        # Mutable data need not resemble the original file. Keep independent
        # evidence for every target in the code that references it instead.
        witnesses = [[(base + p, bytes(expected[p:p + _WITNESS])) for p in picks]]
        witnesses.extend(_spread(sorted(group)) for group in operands.values())
        result.update(verified=True, index=index, fixups_checked=checked, fixups_different=different,
                      code_bytes_checked=size, code_bytes_different=changed, witnesses=witnesses)
        return result

    def _file_mappings(self):
        if not hasattr(self, "_le_file_mappings"):
            from .le import load_le
            self._le_file_mappings = load_le(self._stub()[0]).metadata["file_mappings"]
        return self._le_file_mappings

    def _placed(self):
        """Return the placement if this pause still holds the same loaded copy."""
        if self._le_mapping is None:
            raise ValueError("The LE module has no observed placement; use le_entry or le_map first")
        stop = self._paused_flat_stop()

        def matches(group):
            same = sum(read_ram(self, address, len(data), "physical", stop=stop) == data
                       for address, data in group)
            return same * 2 > len(group)

        if not stop["address_context"]["a20_enabled"] or not all(matches(g) for g in self._le_mapping["witnesses"]):
            raise ValueError("The LE module is not loaded at its observed placement in this state; map it again")
        return stop

    def _to_runtime(self, address, length):
        for index, obj in self._objects().items():
            offset = address - obj["virtual_address"]
            if 0 <= offset <= obj["virtual_size"] - length:
                if index not in self._le_mapping["bases"]:
                    raise ValueError(f"LE object {index} has no fixup that establishes its placement")
                return self._le_mapping["bases"][index] + offset
        raise ValueError("Address range is outside the LE objects")

    def _to_project(self, address):
        if self._le_mapping is not None:
            objects = self._objects()
            for index, base in self._le_mapping["bases"].items():
                if 0 <= address - base < objects[index]["virtual_size"]:
                    return hex(objects[index]["virtual_address"] + address - base)
        return None

    # Reach the program's own first instruction.

    def _require_entry_controls(self):
        """The discovery restore clears native controls and queued input."""
        from .rust_dos_acceleration import _input_complete

        self._check_checkpoint_guards()
        self._require_native_execution()
        if any(getattr(self, key, None) for key in (
                "_hooks", "_overlay", "_keyboard_leases", "_mouse_leases", "_tap_owners",
                "_frame_input_ops", "_frame_pending_ops", "_z_point_owners")) or self._native_control_ids():
            raise ValueError("le_entry requires no debugger points, hooks or held inputs")
        for name in ("_rewind_history", "_cpu_delta_history", "_frame_timeline"):
            history = getattr(self, name, None) or {}
            if history.get("valid") or history.get("frozen") or history.get("mixed_frozen"):
                raise ValueError("le_entry cannot run during active or frozen history")
        status = self._raw_status()
        if (status.get("quiescent") is not True or status.get("input_queue") != 0
                or not _input_complete(self)):
            raise ValueError("le_entry requires an idle guest with no pending input")

    @_locked
    def le_entry(self, *, guest_ms=10000, slice_ms=100, timeout_ms=60000):
        """Stop at the LE entry, before the program's own code has run.

        The extender loads the module after the DOS entry stop. A first pass
        finds its placement, then the entry checkpoint is restored and the
        same load runs again to a breakpoint. The search step doubles, so use
        a smaller ``slice_ms`` for a program that exits very quickly. Files the program writes during
        the first pass are not undone.
        """
        from .debugger import bounded

        bounded(guest_ms, "guest_ms", 1, 600000)
        bounded(slice_ms, "slice_ms", 1, 1000)
        bounded(timeout_ms, "timeout_ms", 1, 600000)
        if self._raw_status().get("stop_seq") != self.initial_stop.get("stop_seq"):
            raise ValueError("le_entry starts from the original DOS entry stop")
        deadline = time.monotonic() + timeout_ms / 1000

        def remaining():
            left = int((deadline - time.monotonic()) * 1000)
            if left <= 0:
                raise ValueError("LE entry was not reached within timeout_ms")
            return left

        self._require_entry_controls()
        start = self.save_state("le-dos-entry.sav")
        placement, elapsed = None, 0
        while placement is None and elapsed < guest_ms:
            step = min(max(slice_ms, elapsed), guest_ms - elapsed)
            result = self.run(guest_ms=step, timeout_ms=remaining())
            elapsed += step
            if result["outcome"] != "guest_time":
                raise ValueError("Stopped before the LE module was found: " + str(result["outcome"]))
            placement = self.le_map(required=False)
        if placement is None:
            raise ValueError("The LE module was not found within guest_ms")
        entry = self._to_runtime(self._le()["declared_entrypoint"], 1)
        mapping = self._le_mapping
        self._require_entry_controls()
        self.load_state(start["artifact"])
        query = f"lin:0x{entry:08X}"
        try:
            raw = self.probe.add_breakpoint(query)
            point = self._native_item(self._breakpoint_items(raw, "breakpoints"), query)["breakpoint_id"]
        except BaseException as error:
            self._close_after_error(error)
            raise
        try:
            result = self.run(guest_ms=elapsed + 1000, timeout_ms=remaining())
        finally:
            if not self.closed:
                try:
                    self.probe.remove_breakpoint(point)
                    if self._native_control_ids():
                        raise RustDOSProbeError("Unexpected debugger controls after LE entry cleanup")
                except BaseException as error:
                    self._close_after_error(error)
                    raise
        registers = self.registers()
        if (result["outcome"] != "breakpoint" or registers.get("cpu_mode") != "protected"
                or int(registers["eip"], 16) != entry or registers["system"]["code32"] is not True
                or int(registers["system"]["segments"]["cs"]["base"], 16) != 0):
            raise RustDOSProbeError("The LE entry was not reached at its observed placement")
        self._le_mapping = None
        placement = self.le_map()
        if self._le_mapping["bases"] != mapping["bases"]:
            self._le_mapping = None
            raise RustDOSProbeError("The LE module moved between two loads from one state")
        answer = dict(outcome="le_entry", placement=placement, checkpoint=start["artifact"],
                      registers=self.registers(), discovery_guest_ms=elapsed)
        self._event("le-entry", dict(outcome="le_entry", entry=placement["entry"], discovery_guest_ms=elapsed))
        return answer

    # Shared debugger operations in LE project addresses.

    @staticmethod
    def _static_number(address):
        if isinstance(address, bool) or not isinstance(address, (int, str)):
            return None
        if isinstance(address, int):
            return address
        if ":" in address:
            return None
        return int(address, 0)

    def _address_string(self, address, cs=None, *, length=1):
        static = self._static_number(address)
        if static is None:
            if isinstance(address, str) and not address.strip().lower().startswith(("lin:", "phys:")):
                raise ValueError("LE projects use flat addresses, not CS:IP")
            if (isinstance(address, dict) and address.get("space") == "linear"
                    and self._runtime_number(address["offset"]) >= _RAM[0]):
                return self._runtime_query(self._runtime_number(address["offset"]), length)
            return super()._address_string(address, cs, length=length)
        if cs is not None:
            raise ValueError("LE projects use flat addresses without CS")
        stop = self._placed()
        return self._runtime_query(self._to_runtime(static, length), length, placed_stop=stop)

    def _runtime_query(self, runtime, length, *, placed_stop=None):
        from .rust_dos_ram import qualify
        stop = placed_stop or self._paused_flat_stop()
        qualify(stop["address_context"] | {"program": stop["program"]}, "physical", runtime, length)
        project = (self._to_project(runtime) if placed_stop is not None
                   else self.project_address(dict(space="linear", offset=runtime)))
        return f"lin:0x{runtime:08X}", int(project, 16) if project else None

    def _translate_static(self, linear, selector, length):
        raise ValueError("This operation " + _FLAT_REFUSAL)

    def _verify_instruction(self, address, cs, linear):
        rows = self.project.disassembly(address=hex(linear), version=self.version["id"], lines=1)["instructions"]
        if not rows or int(rows[0]["address"], 16) != linear:
            raise ValueError("Analyze this address before setting a disassembly breakpoint")
        size = rows[0]["size"]
        stop = self._placed()
        runtime = self._to_runtime(linear, size)
        observed = read_ram(self, runtime, size, "physical", stop=stop)
        if observed != self._relocated(linear, size):
            raise RustDOSProbeError("Runtime code bytes differ from the selected static instruction")
        return f"lin:0x{runtime:08X}", dict(instruction_context=rows[0]["context"], runtime_bytes=observed.hex(),
                                            bytes_verified=True, static_bytes_verified=True,
                                            verification_view="static")

    def _relocated(self, linear, size):
        """Original bytes after the fixups that this placement implies."""
        for index, obj in self._objects().items():
            offset = linear - obj["virtual_address"]
            if 0 <= offset <= obj["virtual_size"] - size:
                data = bytearray(obj["data"][offset:offset + size])
                for fixup in self._fixups():
                    at = fixup["source_offset"] - offset
                    if fixup["source_object"] == index and -4 < at < size:
                        target = fixup["target_object"]
                        if target not in self._le_mapping["bases"]:
                            raise ValueError(f"LE fixup target object {target} has no observed placement")
                        value = (self._le_mapping["bases"][target] + fixup["target_offset"]) & 0xFFFFFFFF
                        for i, byte in enumerate(value.to_bytes(4, "little")):
                            if 0 <= at + i < size:
                                data[at + i] = byte
                return bytes(data)
        raise ValueError("Address range is outside the LE objects")

    def memory(self, address, *, cs=None, length=16):
        static = self._static_number(address)
        if static is None:
            return super().memory(address, cs=cs, length=length)
        if type(length) is not int or not 1 <= length <= 65536:
            raise ValueError("length must be between 1 and 65536")
        if cs is not None:
            raise ValueError("LE projects use flat addresses without CS")
        stop = self._placed()
        runtime = self._to_runtime(static, length)
        data = read_ram(self, runtime, length, "physical", stop=stop)
        return dict(address=dict(space="physical", offset=hex(runtime)), project_address=hex(static),
                    state_seq=stop["state_seq"], stop_seq=stop["stop_seq"], length=length,
                    data_base64=base64.b64encode(data).decode("ascii"), hex=data.hex(), backend=self.backend_name)

    def write_memory(self, address, data_hex, *, expected_hex):
        """Compare and replace flat program bytes; the original file is unchanged."""
        static = self._static_number(address)
        if static is None:
            raise ValueError("LE edits need a flat project address")
        data, expected = bytes.fromhex(data_hex), bytes.fromhex(expected_hex)
        if not 1 <= len(data) <= 65536 or len(expected) != len(data):
            raise ValueError("Memory edits require equal lengths between 1 and 65536 bytes")
        stop = self._placed()
        runtime = self._to_runtime(static, len(data))
        if read_ram(self, runtime, len(data), "physical", stop=stop) != expected:
            raise ValueError("Expected memory bytes or paused state differ, edit refused")
        try:
            after = write_ram(self, runtime, data, expected, "physical", stop["state_seq"])
        except BaseException as error:
            self._close_after_error(error)
            raise
        result = dict(address=f"phys:0x{runtime:08X}", project_address=hex(static), before_hex=expected.hex(),
                      after_hex=data.hex(), state_seq=after["state_seq"],
                      assistance="diagnostic memory edit", static_version_unchanged=True)
        self._event("write-memory", result)
        return result

    def registers(self):
        result = super().registers()
        result["project_address"] = None
        if self._le_mapping is not None and result.get("cpu_mode") == "protected" and result.get("paused") is True:
            result["project_address"] = self._flat_project(result)
        return result

    def _flat_project(self, raw):
        code = raw["system"]["segments"]["cs"]
        if raw["system"].get("code32") is True and int(code["base"], 16) == 0:
            project = self._to_project(int(raw["eip"], 16))
            if project is not None:
                try:
                    self._placed()
                except ValueError:
                    return None
            return project
        return None

    def project_address(self, address):
        """Project a flat runtime address while the observed module is loaded."""
        try:
            self._placed()
            if address["space"] in ("linear", "physical"):
                return self._to_project(self._runtime_number(address["offset"]))
            raw = self.probe.registers()
            if (raw["system"].get("mode") == "protected" and int(raw["cs"], 16) == self._runtime_number(address["segment"])
                    and raw["system"].get("code32") is True and int(raw["system"]["segments"]["cs"]["base"], 16) == 0):
                return self._to_project(self._runtime_number(address["offset"]))
        except (KeyError, TypeError, ValueError):
            pass
        return None

    def _describe_run_stop(self, result, *, observed=None):
        super()._describe_run_stop(result, observed=observed)
        reason = result.get("stop_reason") or {}
        identifier = reason.get("breakpoint_id")
        if isinstance(identifier, str):
            try:
                runtime = self._runtime_linear(identifier.removeprefix("wp:"))
                reason["project_address"] = self.project_address(dict(space="linear", offset=runtime))
            except ValueError:
                pass


def _refuse(name):
    def refused(self, *args, **kwargs):
        raise ValueError(f"{name} {_FLAT_REFUSAL}")
    refused.__name__ = name
    return refused


# These replay or patch conventional memory through the DOS image. Refuse them
# instead of applying stub addresses to an LE project.
for _name in ("layers", "layer_enable", "layer_patch", "code", "capture_code", "branch", "cave", "hook",
              "cpu_delta_record", "rewind_start", "write_registers"):
    if hasattr(RustDOSSession, _name):
        setattr(RustDOSLESession, _name, _refuse(_name))
