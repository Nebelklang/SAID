"""Bind a consumer's applied alternative to a resolved SAID lookup."""

from copy import deepcopy

import re

from .provenance import hash_json


CONSUMABLE_CHECKS = frozenset({"pronunciation", "address_form", "register"})


def lookup(packet, kind, subject):
    """Project one lookup from a resolved full Bible packet."""
    def relevant(entry):
        return (entry.get("kind") == "localization_decision"
                and entry.get("subject") == subject
                and entry.get("check", {}).get("kind") == kind)

    def pin(entry):
        return {"id": entry["id"], "revision": entry["revision"], "sha256": hash_json(entry)}

    matches = sorted((pin(entry) for entry in packet["decisions"] if relevant(entry)), key=lambda row: row["id"])
    uncertain = sorted((pin(row["material"]) for row in packet["uncertain"]
                        if relevant(row["material"])), key=lambda row: row["id"])
    conflicts = sorted(hash_json(row) for row in packet["conflicts"]
                       if any(relevant(entry) for entry in row["material"]))
    if not packet["query"]["mapping_complete"] or uncertain or conflicts or len(matches) > 1:
        specific = "review"
    else:
        specific = "matched" if matches else "absent"
    return {"scope": deepcopy(packet["query"]), "resolver": packet["resolver_version"], "kind": kind,
            "subject": subject, "specific": specific, "matches": matches,
            "uncertain": uncertain, "conflicts": conflicts}


def _validate_origin(resolved, origin, source_id, source_revision, policy_pin):
    if origin == "fallback" and resolved["specific"] != "absent":
        raise ValueError("a fallback receipt requires a resolved specific miss")
    if origin == "specific" and (resolved["specific"] != "matched" or
            (source_id, source_revision) != (resolved["matches"][0]["id"], resolved["matches"][0]["revision"])):
        raise ValueError("the applied rule must match the resolved rule")
    if (origin not in {"fallback", "specific"} or not isinstance(source_id, str) or not source_id
            or type(source_revision) not in (int, str) or not isinstance(policy_pin, str) or not policy_pin):
        raise ValueError("An applied alternative needs its identity, revision and policy pin")


def bind(resolved, *, origin, source_id, source_revision, policy_pin, applied_output):
    """Bind the concrete output used by the producer."""
    _validate_origin(resolved, origin, source_id, source_revision, policy_pin)
    return {"lookup": deepcopy(resolved), "policy_pin": policy_pin,
            "used": {"origin": origin, "id": source_id, "revision": source_revision,
                     "output_sha256": hash_json(applied_output)}}


def _lookup_identity(value):
    if isinstance(value, dict):
        kind, subject = value.get("kind"), value.get("subject")
        if isinstance(kind, str) and kind in CONSUMABLE_CHECKS and isinstance(subject, str) and subject:
            return kind, subject
    return None


def verify(receipt, packet):
    """Check that the producer's receipt still refers to this resolved lookup."""
    if not isinstance(receipt, dict) or set(receipt) != {"lookup", "policy_pin", "used"}:
        raise ValueError("Invalid context receipt")
    previous, used = receipt["lookup"], receipt["used"]
    identity = _lookup_identity(previous)
    if (identity is None or not isinstance(used, dict) or set(used) != {"origin", "id", "revision", "output_sha256"}
            or not isinstance(used["output_sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", used["output_sha256"])):
        raise ValueError("Invalid context receipt")
    current = lookup(packet, *identity)
    if current != previous:
        raise ValueError("Context receipt requires a refreshed lookup")
    _validate_origin(current, used["origin"], used["id"], used["revision"], receipt["policy_pin"])


def verify_acceptance(receipts, packet):
    """Validate all explicitly consumed lookups and store one canonical acceptance."""
    values = receipts if isinstance(receipts, list) else [receipts]
    if not values:
        raise ValueError("A context acceptance needs at least one receipt")
    indexed = {}
    for value in values:
        verify(value, packet)
        identity = _lookup_identity(value["lookup"])
        if identity in indexed:
            raise ValueError("Duplicate lookup in context acceptance")
        indexed[identity] = value
    if len(indexed) == 1:
        return {"dependency": values[0]}
    return {"dependencies": [indexed[identity] for identity in sorted(indexed)]}


def acceptance_lookups(binding):
    """Read the jointly consumed lookups of one stored acceptance version."""
    if "dependencies" in binding:
        values = binding["dependencies"]
        if "dependency" in binding or not isinstance(values, list) or len(values) < 2:
            return ()
    else:
        values = [binding.get("dependency")]
    lookups, seen = [], set()
    for value in values:
        selected = value.get("lookup") if isinstance(value, dict) else None
        identity = _lookup_identity(selected)
        if identity is None or identity in seen or not isinstance(selected.get("scope"), dict):
            return ()
        seen.add(identity)
        lookups.append(selected)
    return lookups
