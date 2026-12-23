#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python -m py_compile app.py legacy/app.py
cmp -s app.py legacy/app.py || { echo 'ERROR: app.py and legacy/app.py differ' >&2; exit 1; }
node --check static/app.js
python - <<'PY'
import ast
from pathlib import Path
p = Path('app.py')
tree = ast.parse(p.read_text(encoding='utf-8'))
routes = []
for node in ast.walk(tree):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                if dec.func.attr == 'route' and dec.args and isinstance(dec.args[0], ast.Constant):
                    routes.append(dec.args[0].value)
print(f'Python Flask route decorators found: {len(routes)}')
for route in routes:
    print(route)
assert len(routes) >= 30, 'Unexpectedly few routes in the legacy production app'
PY
printf '\nPython production files:\n'
test -s Dockerfile
test -s requirements.txt
test -s Procfile
test -s render.yaml
test -s app.py
test -s legacy/app.py
test -d static
printf 'OK: deployment configuration and source files are present.\n'
