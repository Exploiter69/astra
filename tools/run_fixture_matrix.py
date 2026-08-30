#!/usr/bin/env python3
"""Read-only detector matrix runner for a directory of CHATBOT_RESPONSE.txt fixtures."""
from pathlib import Path
import sys
from astra.detection.detector import detect

root = Path(sys.argv[1]).expanduser().resolve() if len(sys.argv) > 1 else Path.home() / 'astra_test_lab'
files = sorted(root.glob('*/CHATBOT_RESPONSE.txt'))
if not files:
    print(f'No CHATBOT_RESPONSE.txt fixtures found under {root}')
    raise SystemExit(2)
for p in files:
    r = detect(p.read_text(encoding='utf-8', errors='replace'))
    print(f'{p.parent.name}: {r.kind} {r.confidence:.0%} files={len(r.files)} commands={len(r.commands)} warnings={len(r.warnings)}')
    for c in r.commands:
        print(f'  [{c.risk.upper():7}] {c.shell:11} {c.command}')
    for w in r.warnings:
        print(f'  [REJECT] {w}')
