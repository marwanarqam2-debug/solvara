#!/usr/bin/env python3
"""Duplication measurement and gate.

Reports non-blank non-comment lines, exact duplicate-line percentage
(raw and filtered of trivial lines), repeated 6-line blocks, and
near-duplicate function pairs at >=0.80 token similarity. Exits 1 when
a ceiling is exceeded; ceilings ratchet down as duplication falls.
"""

from __future__ import annotations

import ast
import hashlib
import multiprocessing
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

# Ceilings start at the first measured level and only ratchet down.
CEILINGS = {"filtered_dup_pct": 30.0, "repeated_blocks": 5000, "near_dup_pairs": 16000}
TRIVIAL = re.compile(r"^[\s()\[\]{},.:;]+$|^(return|pass|else:|try:|except.*:)$")


def source_lines(roots: list[Path]) -> list[tuple[Path, int, str]]:
    lines: list[tuple[Path, int, str]] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            for number, raw in enumerate(path.read_text().splitlines(), 1):
                stripped = raw.strip()
                if stripped and not stripped.startswith("#"):
                    lines.append((path, number, stripped))
    return lines


def function_bodies(roots: list[Path]) -> list[tuple[str, str]]:
    bodies: list[tuple[str, str]] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    tokens = [
                        child.id if isinstance(child, ast.Name) else type(child).__name__
                        for child in ast.walk(node)
                    ]
                    if len(tokens) >= 40:
                        bodies.append((f"{path}:{node.name}", " ".join(tokens)))
    return bodies


def _near_pairs_in_range(
    task: tuple[list[str], list[Counter[str]], list[int]],
) -> int:
    """Count near-duplicate pairs for the given first indices.

    Bodies are sorted by length, so the length-ratio bound
    (2*min >= 0.80*(a+b) implies b <= 1.5*a) lets each row stop at
    the first body longer than 1.5x its own length. Rows are dealt
    round-robin across workers: early rows have far more partners
    than late rows, so contiguous ranges starve most workers.
    """
    texts, multisets, rows = task
    pairs = 0
    for i in rows:
        length_i = len(texts[i])
        for j in range(i + 1, len(texts)):
            length_j = len(texts[j])
            if 2 * length_i < 0.80 * (length_i + length_j):
                break
            total = length_i + length_j
            smaller, larger = sorted((multisets[i], multisets[j]), key=len)
            common = sum(min(count, larger[char]) for char, count in smaller.items())
            if 2 * common < 0.80 * total:
                continue
            if SequenceMatcher(None, texts[i], texts[j]).ratio() >= 0.80:
                pairs += 1
    return pairs


def count_near_pairs(bodies: list[str]) -> int:
    """Exact near-duplicate pair count, parallel over row ranges.

    Character multisets give SequenceMatcher's quick_ratio bound
    without constructing a matcher per pair: quick_ratio is
    2 * |multiset intersection| / (len(a) + len(b)), and it bounds
    ratio() from above, so pairs below the threshold cannot count.
    Sorting by length and splitting rows across processes change
    only the schedule, never the count.
    """
    texts = sorted(bodies, key=len)
    multisets = [Counter(text) for text in texts]
    workers = min(4, multiprocessing.cpu_count() or 1, max(1, len(texts)))
    if workers == 1:
        return _near_pairs_in_range((texts, multisets, list(range(len(texts)))))
    tasks = [(texts, multisets, list(range(k, len(texts), workers))) for k in range(workers)]
    with multiprocessing.Pool(workers) as pool:
        return sum(pool.map(_near_pairs_in_range, tasks))


def main(argv: list[str]) -> int:
    roots = [Path(arg) for arg in argv[1:]] or [Path("src"), Path("tests")]
    lines = source_lines(roots)
    texts = [text for _, _, text in lines]
    counts = Counter(texts)
    duplicate_lines = sum(count - 1 for count in counts.values() if count > 1)
    filtered = [text for text in texts if len(text) > 12 and not TRIVIAL.match(text)]
    filtered_counts = Counter(filtered)
    filtered_dup = sum(count - 1 for count in filtered_counts.values() if count > 1)
    blocks: dict[str, list[str]] = defaultdict(list)
    by_file: dict[Path, list[str]] = defaultdict(list)
    for path, _, text in lines:
        by_file[path].append(text)
    for path, file_lines in by_file.items():
        for index in range(len(file_lines) - 5):
            block = "\n".join(file_lines[index : index + 6])
            digest = hashlib.sha256(block.encode()).hexdigest()
            blocks[digest].append(f"{path}:{index + 1}")
    repeated = {digest: places for digest, places in blocks.items() if len(places) > 1}
    bodies = function_bodies(roots)
    # Character multisets give SequenceMatcher's quick_ratio bound
    # without constructing a matcher per pair: quick_ratio is
    # 2 * |multiset intersection| / (len(a) + len(b)), and it bounds
    # ratio() from above, so pairs below the threshold cannot count.
    near_pairs = count_near_pairs([body for _, body in bodies])
    total = len(lines)
    raw_pct = 100.0 * duplicate_lines / total if total else 0.0
    filtered_pct = 100.0 * filtered_dup / len(filtered) if filtered else 0.0
    print(f"non-blank non-comment lines: {total}")
    print(f"exact duplicate lines raw: {duplicate_lines} ({raw_pct:.2f}%)")
    print(f"exact duplicate lines filtered: {filtered_dup} ({filtered_pct:.2f}%)")
    print(f"repeated 6-line blocks: {len(repeated)}")
    print(f"near-duplicate function pairs >=0.80: {near_pairs}")
    failures = []
    if filtered_pct > CEILINGS["filtered_dup_pct"]:
        failures.append("filtered duplicate percentage above ceiling")
    if len(repeated) > CEILINGS["repeated_blocks"]:
        failures.append("repeated blocks above ceiling")
    if near_pairs > CEILINGS["near_dup_pairs"]:
        failures.append("near-duplicate pairs above ceiling")
    for failure in failures:
        print(f"GATE FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
