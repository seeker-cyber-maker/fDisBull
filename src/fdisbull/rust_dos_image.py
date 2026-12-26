"""Project a DOS image from the original program entry and its relocations."""
import struct


def paragraph_stop(raw, status, mode):
    """A low IP alone cannot qualify a protected, stale or paged stop."""
    if (mode not in ("real", "v86") or status.get("paused") is not True
            or status.get("program") == "" or "cs" not in raw or "ip" not in raw):
        return False
    system = raw.get("system") or {}
    if "icount" not in status and "eip" not in raw:
        # Minimal 16-bit replies lack the full EIP and instruction counter.
        if mode == "real":
            return True
        try:
            cs = system["segments"]["cs"]
            return (system.get("code32") is False and int(cs["base"], 16) == int(raw["cs"], 16) * 16
                    and int(cs["limit"], 16) == 0xffff)
        except (TypeError, ValueError, KeyError):
            return False
    from .rust_dos_trace import _native_hex
    from .rust_dos_transfer import _cache, _identity

    try:
        ip = _native_hex(raw, "ip", 4)
        cs = _native_hex(raw, "cs", 4)
        code = _cache(system["segments"]["cs"])
        return (status["cpu_mode"] == system["mode"] == mode and _identity(status) == _identity(raw)
                and status["cs_ip"] == f"{cs:04X}:{ip:04X}" and _native_hex(raw, "eip", 8) == ip
                and system["code32"] is False and not code["attr"] & 0x4000
                and code["selector"] == cs and code["base"] == cs * 16 and code["limit"] == 0xffff
                and _native_hex(raw, "cr0", 8) & 0x80000001 == int(mode == "v86")
                and bool(_native_hex(raw, "eflags", 8) & 0x20000) == (mode == "v86"))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


class RustDOSImageMixin:
    @staticmethod
    def _runtime_number(value):
        if type(value) is int:
            return value
        if isinstance(value, str):
            return int(value, 16)
        raise ValueError("Runtime address fields must be integers or hexadecimal strings")

    def _launch_document(self):
        """The MZ or COM view DOS starts; an extended program overrides this."""
        return self.project._document(self.version["id"])["dos"]

    def _launch_module(self, base, size):
        region = next((r for r in self.project.regions(self.version["id"]) if r.start == base), None)
        if region is None or len(region.data) < size:
            raise ValueError("Missing original DOS module bytes")
        return region.data[:size]

    def _dos_mapping(self):
        """Compute the original image displacement from the program-entry stop."""
        if hasattr(self, "_image_mapping"):
            return self._image_mapping
        try:
            dos = self._launch_document()
            entry = self._entry_registers
            entry_cs = int((entry.get("segments") or entry)["cs"], 16)
            entry_ip = int(entry.get("ip") or entry.get("instruction_pointer"), 16)
            com = self.project.meta["format"] == "COM"
            header = dos["header_fields"]
            runtime_load = entry_cs - (0 if com else header["e_cs"])
            expected_ip = 0x100 if com else header["e_ip"]
            base = dos["image_base"]
            size = dos["module_size"]
            shift = runtime_load - dos["load_segment"]
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Static DOS mapping is unavailable for this project") from error
        if entry_ip != expected_ip or not (0 if com else 0x10) <= runtime_load <= 0xFFFF:
            raise ValueError("Runtime entry does not establish a DOS load segment")
        if base != dos["load_segment"] * 16 + (0x100 if com else 0):
            raise ValueError("Inconsistent DOS image base")
        if size <= 0 or base + shift * 16 + size > 0x100000:
            raise ValueError("Runtime image would require A20 wrapping")
        self._image_mapping = dos, shift
        return self._image_mapping

    def _verify_loaded_entry(self):
        """Check a file-backed entry prefix before exposing the new session."""
        dos, shift = self._dos_mapping()
        entry = self._entry_registers
        cs = int((entry.get("segments") or entry)["cs"], 16)
        ip = int(entry.get("ip") or entry.get("instruction_pointer"), 16)
        index = (cs - shift) * 16 + ip - dos["image_base"]
        if not 0 <= index < dos["module_size"]:
            # An MZ entry outside the file-backed module cannot be attributed.
            return 0
        size = min(16, dos["module_size"] - index, 0x10000 - ip)
        expected = self._expected_image()[index:index + size]
        runtime = {"space": "segmented", "segment": cs, "offset": ip}
        if self.memory(runtime, length=size)["hex"] != expected.hex():
            raise ValueError("Rust-DOS entry bytes differ from the relocated project image")
        return size

    def project_address(self, address):
        """Only project live addresses at a qualified DOS paragraph stop."""
        status = self._raw_status()
        mode = status.get("cpu_mode")
        if mode not in ("real", "v86") or not paragraph_stop(self.probe.registers(), status, mode):
            return None
        return self._project_dos_address(address)

    def _project_dos_address(self, address):
        """Translate an already qualified DOS address, including retained fetches."""
        try:
            dos, shift = self._dos_mapping()
            runtime = self._runtime_number(address["offset"])
            if address["space"] == "segmented":
                segment = self._runtime_number(address["segment"])
                if not 0 <= segment <= 0xFFFF or not 0 <= runtime <= 0xFFFF:
                    return None
                runtime += segment * 16
            elif address["space"] != "linear":
                return None
            linear = runtime - shift * 16
            if 0 <= linear - dos["image_base"] < dos["module_size"]:
                return hex(linear)
        except (ValueError, TypeError, KeyError):
            pass
        return None

    def _expected_image(self):
        if not hasattr(self, "_relocated_image"):
            dos, shift = self._dos_mapping()
            base, size = dos["image_base"], dos["module_size"]
            image = bytearray(self._launch_module(base, size))
            for relocation in dos["relocations"]:
                index = relocation["linear_address"] - base
                if not 0 <= index <= size - 2:
                    raise ValueError("Relocation is outside the original mapped DOS module")
                word = struct.unpack_from("<H", image, index)[0]
                struct.pack_into("<H", image, index, (word + shift) & 0xFFFF)
            self._relocated_image = bytes(image)
        return self._relocated_image
