"""Independent synthetic and private-corpus tests for v2 room catalog parsing."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

import room_catalog

CODE = b"\x00"
SOURCE = {"version": 2, "code_sha256": sha256(CODE).hexdigest(), "code_size": 1,
          "profile": "amiga-v2-isolated", "manifest_sha256": sha256(b"m").hexdigest(),
          "source_receipt_sha256": sha256(b"r").hexdigest(), "script_id": 1}


def room_binding(data, room_id=3):
    return {"type": "room", "id": room_id, "size": len(data),
            "available": True, "sha256": sha256(data).hexdigest()}


def room_fixture():
    # Header + two object offset arrays + one sound and one script ID.
    b = bytearray(28)
    b[2:4] = b"\x00\x00"
    b[4:6] = (320).to_bytes(2, "little")
    b[6:8] = (128).to_bytes(2, "little")
    b[0x0a:0x0c] = (120).to_bytes(2, "little")
    b[0x15] = 40
    b[0x18:0x1a] = (100).to_bytes(2, "little")
    b[0x1a:0x1c] = (104).to_bytes(2, "little")
    b[20], b[22], b[23] = 2, 1, 1
    b.extend((120).to_bytes(2, "little"))
    b.extend((132).to_bytes(2, "little"))
    b.extend((144).to_bytes(2, "little"))
    b.extend((156).to_bytes(2, "little"))
    b.extend(bytes([7, 9]))
    # Image resources and code resources can alias other resource extents.
    # Distinct offsets are used here to keep the synthetic expected values clear.
    while len(b) < 168: b.append(0)
    for off, size, payload in ((120, 8, b"IMAG"), (132, 8, b"IMB!"),
                               (144, 10, b"\x34\x12"), (156, 10, b"\x78\x56")):
        b[off:off+2] = size.to_bytes(2, "little")
        b[off+4:off+4+len(payload)] = payload
    # Box table at 40: two simple adjacent boxes and a 2x2 next-hop matrix.
    b[40] = 2
    b[41:49] = bytes([0, 10, 0, 10, 0, 10, 0, 0])
    b[49:57] = bytes([0, 10, 10, 20, 10, 20, 0, 0])
    b[57:63] = bytes([0, 2, 0, 1, 0, 1])
    # Exit/entry script spans occupy the tail.
    b[100:104] = b"EXIT"
    b[104:108] = b"ENTR"
    b.extend(b"TAIL")
    b[:2] = len(b).to_bytes(2, "little")
    return bytes(b)


class RoomCatalogTests(unittest.TestCase):
    def test_synthetic_room_inventory_and_boundaries(self):
        data = room_fixture()
        result = room_catalog.inspect_room_catalog(data, room_id=3, source=SOURCE, resource_entry=room_binding(data))
        self.assertEqual(result["schema"], "fdisbull-scumm-v2-room-catalog-1")
        self.assertEqual(result["room"]["sha256"], sha256(data).hexdigest())
        self.assertEqual(result["dimensions_pixels"], {"width": 320, "height": 128})
        self.assertEqual(result["object_directory"]["obim_offsets"], [120, 132])
        self.assertEqual(result["object_directory"]["obcd_offsets"], [144, 156])
        self.assertEqual([o["obcd"]["object_id"] for o in result["object_directory"]["objects"]], [0x1234, 0x5678])
        self.assertEqual(result["dependencies"], {"sound_resource_ids": [7], "script_resource_ids": [9]})
        self.assertEqual(result["room_scripts"]["exit"]["size"], 4)
        self.assertEqual(result["room_scripts"]["entry"]["size"], len(data) - 104)
        self.assertEqual(result["walkboxes"]["count"], 2)
        self.assertFalse(result["qualification"]["objects_instantiated"])
        self.assertFalse(result["qualification"]["entry_exit_scripts_executed"])

    def test_duplicate_object_ids_and_aliased_subresources_are_preserved(self):
        data = bytearray(room_fixture())
        # Point object 1's OBCD and object 0's OBIM at the same bounded resource.
        data[28+4+2:28+4+4] = (144).to_bytes(2, "little")
        data[28:30] = (144).to_bytes(2, "little")
        data[144+4:144+6] = (0x1234).to_bytes(2, "little")
        data[:2] = len(data).to_bytes(2, "little")
        result = room_catalog.inspect_room_catalog(bytes(data), room_id=3, source=SOURCE, resource_entry=room_binding(bytes(data)))
        self.assertEqual(result["object_directory"]["objects"][0]["obim"]["offset"], 144)
        self.assertEqual(result["object_directory"]["objects"][1]["obcd"]["offset"], 144)

    def test_bad_source_or_whole_resource_identity_is_rejected(self):
        data = room_fixture()
        bad = dict(SOURCE, version=1)
        with self.assertRaises(room_catalog.RoomCatalogError):
            room_catalog.inspect_room_catalog(data, room_id=3, source=bad, resource_entry=room_binding(data))
        altered = bytearray(data); altered[0] ^= 1
        with self.assertRaises(room_catalog.RoomCatalogError):
            room_catalog.inspect_room_catalog(bytes(altered), room_id=3, source=SOURCE, resource_entry=room_binding(bytes(altered)))
        for room_id in (True, 0, 256, 3.0):
            with self.subTest(room_id=room_id), self.assertRaises(room_catalog.RoomCatalogError):
                room_catalog.inspect_room_catalog(data, room_id=room_id, source=SOURCE, resource_entry=room_binding(data, room_id))
        wrong = room_binding(data); wrong["sha256"] = "f" * 64
        with self.assertRaises(room_catalog.RoomCatalogError):
            room_catalog.inspect_room_catalog(data, room_id=3, source=SOURCE, resource_entry=wrong)
        wrong = room_binding(data); wrong["available"] = False
        with self.assertRaises(room_catalog.RoomCatalogError):
            room_catalog.inspect_room_catalog(data, room_id=3, source=SOURCE, resource_entry=wrong)

    def test_directory_counts_and_dependency_extents_are_bounded(self):
        data = room_fixture()
        mutations = []
        bad = bytearray(data); bad[20] = 255; mutations.append(bytes(bad))
        bad = bytearray(data); bad[22] = 255; mutations.append(bytes(bad))
        bad = bytearray(data); bad[23] = 255; mutations.append(bytes(bad))
        bad = bytearray(data); bad[28:30] = (65535).to_bytes(2, "little"); mutations.append(bytes(bad))
        bad = bytearray(data); bad[28+4:28+6] = (65535).to_bytes(2, "little"); mutations.append(bytes(bad))
        bad = bytearray(data); bad[144:146] = (65535).to_bytes(2, "little"); mutations.append(bytes(bad))
        bad = bytearray(data); bad[0x18:0x1a] = (200).to_bytes(2, "little"); mutations.append(bytes(bad))
        for item in mutations:
            with self.subTest(head=item[:28].hex()), self.assertRaises(room_catalog.RoomCatalogError):
                room_catalog.inspect_room_catalog(item, room_id=3, source=SOURCE, resource_entry=room_binding(item))

    def test_missing_exit_or_entry_is_not_invented(self):
        data = bytearray(room_fixture())
        data[0x18:0x1a] = b"\0\0"
        data[0x1a:0x1c] = b"\0\0"
        data[:2] = len(data).to_bytes(2, "little")
        result = room_catalog.inspect_room_catalog(bytes(data), room_id=3, source=SOURCE, resource_entry=room_binding(bytes(data)))
        self.assertIsNone(result["room_scripts"]["exit"])
        self.assertIsNone(result["room_scripts"]["entry"])


if __name__ == "__main__":
    unittest.main()
