#!/usr/bin/env python3
"""Compare high-level admin action names in the Flask reference and Axum port.
This is a static audit only; matching names do not prove behavioral equivalence.
"""
from pathlib import Path
import re
root = Path(__file__).resolve().parents[1]
legacy = (root / 'legacy/app.py').read_text(encoding='utf-8')
rust = (root / 'src/main.rs').read_text(encoding='utf-8')
# Extract literal action comparisons from the original Flask admin handler.
legacy_actions = set(re.findall(r'action\s*==\s*["\']([a-z_]+)["\']', legacy))
for group in re.findall(r'action\s+in\s+\(([^)]*)\)', legacy):
    legacy_actions.update(re.findall(r'["\']([a-z_]+)["\']', group))
rust_actions = set(re.findall(r'"([a-z_]+)"\s*(?:\||if)', rust))
# Also include individual Rust match arms and guarded action patterns.
rust_actions.update(re.findall(r'^\s*"([a-z_]+)"\s*=>', rust, re.M))
missing = sorted(legacy_actions - rust_actions)
print(f'Legacy admin action names: {len(legacy_actions)}')
print(f'Rust action names (static scan): {len(rust_actions)}')
print('Potentially missing actions:')
for action in missing:
    print(f'  {action}')
print('NOTE: This is a conservative static comparison, not a functional test.')
