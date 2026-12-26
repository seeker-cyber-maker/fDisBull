"""Persistent partial Z observations; no input dispatch or availability inference."""

import hashlib
import json
import re
from copy import deepcopy

from .agi_geometry import activation_zone
from .agi_links import link_pickup_constraints

FORMAT = "dotbox-agi-z-slice-1"
LIMIT = 65536
_DDL = """CREATE TABLE IF NOT EXISTS dotbox_agi_slices (
    version INTEGER NOT NULL REFERENCES versions(id),
    name TEXT NOT NULL,
    payload BLOB NOT NULL CHECK(typeof(payload) = 'blob' AND length(payload) BETWEEN 1 AND 65536),
    PRIMARY KEY (version, name)
)"""


def _hash(value):
    if not isinstance(value, str) or re.fullmatch("[0-9a-f]{64}", value) is None:
        raise ValueError("Expected SHA-256 identity")
    return value


def _int(value, low=0, high=65535):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid bounded integer")
    return value


def encode_slice(doc):
    if (
        not isinstance(doc, dict)
        or set(doc) != {"format", "binding", "room", "actions"}
        or doc["format"] != FORMAT
    ):
        raise ValueError("Invalid Z slice")
    binding = doc["binding"]
    if not isinstance(binding, dict) or set(binding) != {
        "program_sha256",
        "logic_sha256",
        "logic",
    }:
        raise ValueError("Invalid slice binding")
    _hash(binding["program_sha256"])
    _hash(binding["logic_sha256"])
    _int(binding["logic"], 0, 255)
    _int(doc["room"], 0, 255)
    if not isinstance(doc["actions"], list) or len(doc["actions"]) > 32:
        raise ValueError("Slice exceeds action budget")
    seen = set()
    for action in doc["actions"]:
        if not isinstance(action, dict) or set(action) != {
            "id",
            "command_offset",
            "inventory",
            "spatial",
            "remaining_guards",
            "provenance",
        }:
            raise ValueError("Invalid action schema")
        ident = action["id"]
        if (
            not isinstance(ident, str)
            or re.fullmatch("pickup-[0-9]+", ident) is None
            or ident in seen
        ):
            raise ValueError("Invalid/duplicate action ID")
        seen.add(ident)
        _int(action["command_offset"])
        if (
            not isinstance(action["inventory"], list)
            or not 1 <= len(action["inventory"]) <= 32
        ):
            raise ValueError("Invalid pickup effects")
        for item in action["inventory"]:
            _int(item, 0, 255)
        atoms = action["spatial"]
        if not isinstance(atoms, list) or not 1 <= len(atoms) <= 8:
            raise ValueError("Invalid spatial clauses")
        for atom in atoms:
            if not isinstance(atom, dict) or set(atom) != {
                "predicate",
                "screen_object",
                "rect_inclusive",
                "negated",
            }:
                raise ValueError("Invalid spatial atom")
            _int(atom["screen_object"], 0, 255)
            # Schema validation uses the same predicate rules without rasterizing a room.
            activation_zone(
                atom["predicate"],
                atom["rect_inclusive"],
                actor_width=1,
                negated=atom["negated"],
                width=1,
                height=1,
            )
        if (
            not isinstance(action["remaining_guards"], list)
            or len(action["remaining_guards"]) > 128
        ):
            raise ValueError("Invalid remaining guards")
        if not isinstance(action["provenance"], dict):
            raise ValueError("Invalid action provenance")
    try:
        data = json.dumps(
            doc, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError) as error:
        raise ValueError("Invalid slice JSON") from error
    if len(data) > LIMIT:
        raise ValueError("Slice exceeds byte budget")
    # JSON coerces non-string mapping keys and tuples. A saved revision must
    # reproduce the caller's document when another process loads it.
    try:
        same_document = json.loads(data) == doc
    except RecursionError as error:
        raise ValueError("Slice JSON exceeds nesting bounds") from error
    if not same_document:
        raise ValueError("Slice fields must round-trip as JSON")
    return data


def build_slice(logic, *, program_sha256, room):
    links = link_pickup_constraints(logic)["links"]
    actions = []
    for link in links:
        actions.append(
            {
                "id": f"pickup-{link['command_offset']}",
                "command_offset": link["command_offset"],
                "inventory": [row["operands"][0] for row in link["pickup_effects"]],
                "spatial": [
                    {
                        key: atom[key]
                        for key in (
                            "predicate",
                            "screen_object",
                            "rect_inclusive",
                            "negated",
                        )
                    }
                    for atom in link["spatial_guards"]
                ],
                "remaining_guards": deepcopy(link["ordered_guards"]),
                "provenance": {
                    key: deepcopy(link[key])
                    for key in (
                        "source",
                        "flag",
                        "reset_offset",
                        "set_offset",
                        "refusal_offset",
                    )
                },
            }
        )
    doc = {
        "format": FORMAT,
        "binding": {
            "program_sha256": program_sha256,
            "logic_sha256": logic["source"]["sha256"],
            "logic": logic["logic"],
        },
        "room": room,
        "actions": actions,
    }
    encode_slice(doc)
    return doc


def _revision(data):
    return f"zslice-{hashlib.sha256(data).hexdigest()}.json"


def _stored_bytes(project, version, name):
    # Keep a damaged or externally modified large value out of Python memory.
    row = project.db.execute(
        """SELECT CASE WHEN typeof(payload) = 'blob' AND length(payload) BETWEEN 1 AND ?
                       THEN payload END FROM dotbox_agi_slices WHERE version = ? AND name = ?""",
        (LIMIT, version, name),
    ).fetchone()
    if row is None:
        raise ValueError("Unknown slice revision")
    if row[0] is None:
        raise ValueError("Invalid stored slice payload")
    return row[0]


def save_slice(project, doc, *, version=1):
    """Save validated canonical JSON in a source-bound DotBox ControlStore."""
    data = encode_slice(doc)
    name = _revision(data)
    bound_program = json.loads(data)["binding"]["program_sha256"]
    with project.transaction(write=True):
        if project.source_binding_sha256(version) != bound_program:
            raise ValueError("Project/source binding mismatch")
        project.db.execute(_DDL)
        project.db.execute(
            """INSERT INTO dotbox_agi_slices(version, name, payload) VALUES (?, ?, ?)
               ON CONFLICT(version, name) DO NOTHING""",
            (version, name, data),
        )
        if _stored_bytes(project, version, name) != data:
            raise ValueError("Stored slice identity mismatch")
    return name


def load_slice(project, name, *, version=1):
    """Read an explicit immutable revision, verifying its content and executable binding."""
    if (
        not isinstance(name, str)
        or re.fullmatch(r"zslice-[0-9a-f]{64}\.json", name) is None
    ):
        raise ValueError("Expected explicit slice revision name")
    with project.transaction():
        source_sha256 = project.source_binding_sha256(version)
        exists = project.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dotbox_agi_slices'"
        ).fetchone()
        if exists is None:
            raise ValueError("Unknown slice revision")
        raw = _stored_bytes(project, version, name)
    if _revision(raw) != name:
        raise ValueError("Stored slice identity mismatch")
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ValueError("Invalid stored slice JSON") from error
    if encode_slice(doc) != raw:
        raise ValueError("Stored slice JSON is not canonical")
    if doc["binding"]["program_sha256"] != source_sha256:
        raise ValueError("Project/source binding mismatch")
    return doc


def observe_slice(doc, snapshot, *, expected_context):
    """Use caller-bound frozen observations; never read or mutate a live guest.

    The controller must supply the expected run/generation/frame independently.
    This detects mismatches, not dishonest callers or current wall-clock freshness.
    """
    encode_slice(doc)

    def context(value):
        if not isinstance(value, dict) or set(value) != {
            "run_id",
            "generation",
            "frame_id",
        }:
            raise ValueError("Expected run/generation/frame context")
        if not isinstance(value["run_id"], str) or not 1 <= len(value["run_id"]) <= 128:
            raise ValueError("Invalid run ID")
        _int(value["generation"], 0, 2**53 - 1)
        _int(value["frame_id"], 0, 2**53 - 1)
        return value

    context(expected_context)
    context(snapshot["context"])
    matched = (
        snapshot["binding"] == doc["binding"]
        and snapshot["room"] == doc["room"]
        and snapshot["context"] == expected_context
    )
    actions = []
    for action in doc["actions"]:
        clauses = []
        for atom in action["spatial"]:
            pose = (
                snapshot.get("poses", {}).get(str(atom["screen_object"]))
                if matched
                else None
            )
            status = "unknown"
            if pose is not None:
                x = _int(pose["x"], 0, 159)
                y = _int(pose["y"], 0, 167)
                width = _int(pose["width"], 1, 160)
                # Recompute for current width; never reuse a previous cel's mask.
                zone = activation_zone(
                    atom["predicate"],
                    atom["rect_inclusive"],
                    actor_width=width,
                    negated=atom["negated"],
                )
                status = (
                    "pass"
                    if any(
                        row == y and left <= x < right
                        for row, left, right in zone["row_runs"]
                    )
                    else "fail"
                )
            clauses.append({"atom": deepcopy(atom), "status": status})
        actions.append(
            {
                "id": action["id"],
                "inventory": list(action["inventory"]),
                "spatial": clauses,
                "remaining_guards": deepcopy(action["remaining_guards"]),
                "action_availability": "unknown",
            }
        )
    return {
        "format": "dotbox-z-observation-1",
        "context": deepcopy(snapshot["context"]),
        "context_matches": matched,
        "actions": actions,
        "partial": True,
        "action_availability": "unknown",
    }
