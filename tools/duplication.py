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
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

# Ceilings start at the first measured level and only ratchet down.
CEILINGS = {"filtered_dup_pct": 26.8, "repeated_blocks": 65, "near_dup_pairs": 52}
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
    multisets = [Counter(body) for _, body in bodies]
    near_pairs = 0
    for i in range(len(bodies)):
        for j in range(i + 1, len(bodies)):
            total = len(bodies[i][1]) + len(bodies[j][1])
            if 2 * min(len(bodies[i][1]), len(bodies[j][1])) < 0.80 * total:
                continue
            smaller, larger = sorted((multisets[i], multisets[j]), key=len)
            common = sum(min(count, larger[char]) for char, count in smaller.items())
            if 2 * common < 0.80 * total:
                continue
            if SequenceMatcher(None, bodies[i][1], bodies[j][1]).ratio() >= 0.80:
                near_pairs += 1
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
