"""Duplicate / entity-resolution candidates.

Blocking on cheap normalised keys (email, phone, name tokens) keeps this
near-linear, then candidate pairs are scored with token Jaccard plus a
from-scratch Levenshtein ratio.  Output is *candidates for human review* --
the tool never merges customer records on its own.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

from .coercion import normalize_key, normalize_name
from .models import DuplicateCandidate


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def similarity(a: str, b: str) -> float:
    """Blend of edit-distance ratio and token Jaccard, in [0, 1]."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    edit_ratio = 1.0 - levenshtein(a, b) / max(len(a), len(b))
    tokens_a, tokens_b = set(a.split()), set(b.split())
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    return round(0.6 * edit_ratio + 0.4 * jaccard, 6)


def _numeric_only_difference(a: str, b: str) -> bool:
    tokens_a, tokens_b = a.split(), b.split()
    if len(tokens_a) != len(tokens_b):
        return False
    differing = [(x, y) for x, y in zip(tokens_a, tokens_b) if x != y]
    return bool(differing) and all(x.isdigit() and y.isdigit() for x, y in differing)


def _row_id(row: Mapping[str, Any], pk: str, index: int) -> str:
    value = row.get(pk)
    return str(value) if value not in (None, "") else f"row-{index + 1}"


def find_duplicate_candidates(
    rows: Sequence[Mapping[str, Any]],
    primary_key: str,
    name_field: str = "name",
    email_field: str = "email",
    phone_field: str = "phone",
    threshold: float = 0.82,
) -> list[DuplicateCandidate]:
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be within [0, 1]")
    ids = [_row_id(row, primary_key, i) for i, row in enumerate(rows)]
    names = [normalize_name(row.get(name_field, "")) for row in rows]
    emails = [normalize_key(row.get(email_field, "")) for row in rows]
    phones = [normalize_key(row.get(phone_field, "")) for row in rows]

    # Blocking: only pairs sharing a key are ever compared.
    blocks: dict[str, list[int]] = defaultdict(list)
    for i in range(len(rows)):
        if emails[i]:
            blocks[f"email:{emails[i]}"].append(i)
        if phones[i]:
            blocks[f"phone:{phones[i]}"].append(i)
        tokens = names[i].split()
        if tokens:
            blocks[f"name:{tokens[0]}"].append(i)
            blocks[f"namekey:{normalize_key(names[i])}"].append(i)

    compared: set[tuple[int, int]] = set()
    candidates: list[DuplicateCandidate] = []
    for members in blocks.values():
        if len(members) > 200:  # pathological block (e.g. blank-ish token)
            continue
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                i, j = sorted((members[x], members[y]))
                if (i, j) in compared or ids[i] == ids[j]:
                    continue  # identical PK is reported by the validator
                compared.add((i, j))
                reasons: list[str] = []
                name_score = (similarity(names[i], names[j])
                              if names[i] and names[j] else 0.0)
                score = name_score
                if emails[i] and emails[i] == emails[j]:
                    reasons.append("same email")
                    score = max(score, 0.97)
                if phones[i] and phones[i] == phones[j]:
                    reasons.append("same phone")
                    score = max(score, 0.93)
                if names[i] and names[i] == names[j]:
                    reasons.append("same normalised name")
                    score = max(score, 0.95)
                elif (name_score >= max(threshold, 0.90)
                        and not _numeric_only_difference(names[i], names[j])):
                    # Name-only matches need a higher bar: "Acme Logistics 12"
                    # vs "Acme Logistics 123" are different customers, and
                    # flagging them would bury reviewers in false positives.
                    reasons.append(f"similar name ({name_score:.2f})")
                elif not reasons:
                    score = min(score, threshold - 0.01) if threshold else 0.0
                if score >= threshold and reasons:
                    candidates.append(DuplicateCandidate(
                        row_a=ids[i], row_b=ids[j], score=round(score, 4),
                        reasons=reasons))
    candidates.sort(key=lambda c: (-c.score, c.row_a, c.row_b))
    return candidates


def cluster_duplicates(candidates: Sequence[DuplicateCandidate]) -> list[list[str]]:
    """Union-find clustering of candidate pairs into review groups."""
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for cand in candidates:
        ra, rb = find(cand.row_a), find(cand.row_b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    groups: dict[str, list[str]] = defaultdict(list)
    for node in list(parent):
        groups[find(node)].append(node)
    clusters = [sorted(members) for members in groups.values() if len(members) > 1]
    return sorted(clusters)
