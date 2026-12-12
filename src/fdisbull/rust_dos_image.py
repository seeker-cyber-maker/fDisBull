"""Project a DOS image from the original program entry and its relocations."""
import struct


class RustDOSImageMixin:
    @staticmethod
    def _runtime_number(value):
        if type(value) is int:
            return value
        if isinstance(value, str):
            return int(value, 16)
        raise ValueError("Runtime address fields must be integers or hexadecimal strings")

    def _dos_mapping(self):
        """Compute the original image displacement from the program-entry stop."""
        if hasattr(self, "_image_mapping"):
            return self._image_mapping
        try:
            dos = self.project._document(self.version["id"])["dos"]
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
        """Project an explicitly qualified runtime address inside the DOS image."""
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
            region = next((r for r in self.project.regions(self.version["id"]) if r.start == base), None)
            if region is None or len(region.data) < size:
                raise ValueError("Missing original DOS module bytes")
            image = bytearray(region.data[:size])
            for relocation in dos["relocations"]:
                index = relocation["linear_address"] - base
                if not 0 <= index <= size - 2:
                    raise ValueError("Relocation is outside the original mapped DOS module")
                word = struct.unpack_from("<H", image, index)[0]
                struct.pack_into("<H", image, index, (word + shift) & 0xFFFF)
            self._relocated_image = bytes(image)
        return self._relocated_image
