"""Bounded source-bound inventory of legacy Amiga SCUMM v2 room records.

This is a read-only host parser. It does not load a room into the native CPU,
execute entry/exit scripts, instantiate objects, or tick actors.

SPDX-License-Identifier: GPL-2.0-or-later
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import re

import navigation

SCHEMA = "fdisbull-scumm-v2-room-catalog-1"


class RoomCatalogError(ValueError):
    """A v2 room span or source identity cannot be admitted."""


def _need(ok: bool, message: str) -> None:
    if not ok:
        raise RoomCatalogError(message)


def _u16(data: bytes, offset: int, label: str) -> int:
    _need(0 <= offset <= len(data) - 2, f"{label} word exceeds room span")
    return data[offset] | (data[offset + 1] << 8)


def _source(source: dict) -> None:
    fields = {"version", "code_sha256", "code_size", "profile", "manifest_sha256",
              "source_receipt_sha256", "script_id"}
    _need(type(source) is dict and fields <= source.keys(), "source identity is incomplete")
    _need(type(source["version"]) is int and source["version"] == 2, "SCUMM v2 source required")
    _need(source["profile"] == "amiga-v2-isolated", "Explicit isolated Amiga v2 profile required")
    _need(type(source["code_size"]) is int and 1 <= source["code_size"] <= 65536,
          "source code size is invalid")
    _need(type(source["script_id"]) is int and 1 <= source["script_id"] <= 255,
          "source script ID is invalid")
    for key in ("code_sha256", "manifest_sha256", "source_receipt_sha256"):
        _need(type(source[key]) is str and re.fullmatch(r"[0-9a-f]{64}", source[key]) is not None,
              f"source {key} is not a lowercase SHA-256")


def _subresource(data: bytes, offset: int, kind: str, minimum: int) -> dict:
    _need(type(offset) is int and minimum <= offset <= len(data) - 2,
          f"{kind} offset is outside the room")
    size = _u16(data, offset, f"{kind} size")
    _need(size >= minimum and offset + size <= len(data),
          f"{kind} extent exceeds the room or is too short")
    result = {"offset": offset, "size": size, "sha256": sha256(data[offset:offset + size]).hexdigest()}
    if kind == "OBCD":
        _need(size >= 6, "OBCD lacks its object ID word")
        result["object_id"] = _u16(data, offset + 4, "OBCD object ID")
    return result


def inspect_room_catalog(room_bytes: bytes, *, room_id: int, source: dict, resource_entry: dict) -> dict:
    """Inventory the v2 room header, object offset tables and local dependencies.

    Offsets are relative to the complete decoded old-bundle room resource,
    including its four-byte resource header. OBIM/OBCD aliases are retained:
    the reference uses two independent offset arrays and does not require the
    pointed-to extents to be disjoint.
    """
    _source(source)
    _need(type(room_id) is int and 1 <= room_id <= 255, "room_id must be in 1..255")
    _need(type(room_bytes) is bytes and 28 <= len(room_bytes) <= 65535,
          "room_bytes must be immutable whole decoded v2 room bytes")
    _need(_u16(room_bytes, 0, "room length") == len(room_bytes),
          "room length header differs from supplied whole-resource span")
    entry_fields = {"type", "id", "size", "available", "sha256"}
    _need(type(resource_entry) is dict and entry_fields <= resource_entry.keys(),
          "resource_entry must identify the admitted room bank slot")
    _need(resource_entry["type"] == "room" and type(resource_entry["id"]) is int
          and resource_entry["id"] == room_id, "resource_entry identifies a different room slot")
    _need(resource_entry["available"] is True and type(resource_entry["size"]) is int
          and resource_entry["size"] == len(room_bytes), "room bank slot is unavailable or has a different size")
    room_digest = sha256(room_bytes).hexdigest()
    _need(type(resource_entry["sha256"]) is str and resource_entry["sha256"] == room_digest,
          "room bytes differ from the admitted resource bank identity")

    width, height = _u16(room_bytes, 4, "room width"), _u16(room_bytes, 6, "room height")
    image_offset = _u16(room_bytes, 0x0a, "room image offset")
    exit_offset = _u16(room_bytes, 0x18, "exit script offset")
    entry_offset = _u16(room_bytes, 0x1a, "entry script offset")
    object_count, sound_count, script_count = room_bytes[20], room_bytes[22], room_bytes[23]

    directory_offset = 28
    directory_size = 4 * object_count + sound_count + script_count
    _need(directory_offset + directory_size <= len(room_bytes),
          "room object/dependency directory exceeds resource")
    if image_offset:
        _need(4 <= image_offset <= len(room_bytes) - 2, "room image offset is outside resource")
    if exit_offset:
        _need(28 <= exit_offset <= len(room_bytes), "exit script offset is outside room body")
    if entry_offset:
        _need(28 <= entry_offset <= len(room_bytes), "entry script offset is outside room body")
    _need(not exit_offset or entry_offset >= exit_offset,
          "entry script precedes the exit script")
    _need(not exit_offset or entry_offset != 0,
          "exit script is present but entry boundary is absent")

    obim_offsets = [_u16(room_bytes, directory_offset + 2 * i, "OBIM directory")
                    for i in range(object_count)]
    obcd_base = directory_offset + 2 * object_count
    obcd_offsets = [_u16(room_bytes, obcd_base + 2 * i, "OBCD directory")
                    for i in range(object_count)]
    dependencies = directory_offset + 4 * object_count
    sound_resource_ids = list(room_bytes[dependencies:dependencies + sound_count])
    script_resource_ids = list(room_bytes[dependencies + sound_count:dependencies + sound_count + script_count])

    objects = []
    for index, (obim_offset, obcd_offset) in enumerate(zip(obim_offsets, obcd_offsets)):
        _need(4 <= obim_offset < len(room_bytes), "OBIM pointer is outside the room")
        # Legacy v2 OBIM pointers are not uniformly prefixed by a length word;
        # retain the pointer only rather than misreading image bytes as a size.
        obim = {"offset": obim_offset}
        obcd = _subresource(room_bytes, obcd_offset, "OBCD", 6)
        objects.append({"directory_index": index, "obim": obim, "obcd": obcd})

    exit_script = None
    if exit_offset:
        end = entry_offset
        exit_script = {"offset": exit_offset, "size": end - exit_offset,
                       "bytes_sha256": sha256(room_bytes[exit_offset:end]).hexdigest()}
    entry_script = None
    if entry_offset:
        entry_script = {"offset": entry_offset, "size": len(room_bytes) - entry_offset,
                        "bytes_sha256": sha256(room_bytes[entry_offset:]).hexdigest()}

    try:
        geometry = navigation.inspect_room(room_bytes, room_id=room_id, source=source)
        walkboxes = {"admitted": True, "count": geometry["box_table"]["count"],
                     "table_offset": geometry["box_table"]["offset"],
                     "matrix_offset": geometry["matrix"]["offset"],
                     "matrix_size": geometry["matrix"]["size"]}
    except navigation.NavigationInputError as error:
        walkboxes = {"admitted": False, "reason": str(error)}

    return deepcopy({
        "schema": SCHEMA,
        "source": source,
        "room": {"id": room_id, "size": len(room_bytes), "sha256": room_digest},
        "resource_binding": resource_entry,
        "dimensions_pixels": {"width": width, "height": height},
        "room_image_offset": image_offset,
        "room_scripts": {"exit": exit_script, "entry": entry_script},
        "object_directory": {"offset": directory_offset, "count": object_count,
                              "obim_offsets": obim_offsets, "obcd_offsets": obcd_offsets,
                              "objects": objects},
        "dependencies": {"sound_resource_ids": sound_resource_ids, "script_resource_ids": script_resource_ids},
        "walkboxes": walkboxes,
        "qualification": {"whole_resource_identity_checked": True,
                          "object_payloads_decoded": False,
                          "room_image_decoded": False,
                          "entry_exit_scripts_executed": False,
                          "dependencies_loaded": False,
                          "objects_instantiated": False,
                          "room_current": False,
                          "actor_state_initialized": False,
                          "native_execution_performed": False},
    })
