#!/usr/bin/env python3
"""Static audit for the selected production runtime (Flask + Gunicorn).

This intentionally does not claim that the app has been started or that the
PostgreSQL integration works. It verifies only deploy configuration and source
route parity.
"""
from pathlib import Path
import ast
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
checks = []
def check(label, ok, detail):
    checks.append((label, bool(ok), detail))

def routes(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            if not (isinstance(dec.func.value, ast.Name) and dec.func.value.id == 'app' and dec.func.attr == 'route'):
                continue
            if not dec.args or not isinstance(dec.args[0], ast.Constant) or not isinstance(dec.args[0].value, str):
                continue
            path_value = dec.args[0].value
            methods = {'GET'}
            for kw in dec.keywords:
                if kw.arg == 'methods' and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                    methods = {elt.value for elt in kw.value.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
            for method in methods:
                found.add((method, path_value))
    return found

app = ROOT / 'app.py'
legacy = ROOT / 'legacy' / 'app.py'
docker = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
proc = (ROOT / 'Procfile').read_text(encoding='utf-8')
render = (ROOT / 'render.yaml').read_text(encoding='utf-8')
req = (ROOT / 'requirements.txt').read_text(encoding='utf-8')

check('Python app entrypoint exists', app.is_file(), 'app.py is the production Flask entrypoint')
check('Production app matches legacy reference', app.is_file() and legacy.is_file() and app.read_bytes() == legacy.read_bytes(), 'app.py and legacy/app.py are byte-identical')
check('Docker uses Python 3.12', bool(re.search(r'^FROM python:3\.12-slim', docker, re.M)), 'Docker base image is Python 3.12')
check('Docker installs requirements', 'COPY requirements.txt' in docker and 'pip install' in docker, 'dependencies installed in image')
check('Docker starts Gunicorn on public port', 'gunicorn' in docker and '0.0.0.0:${PORT:-10000}' in docker, 'Gunicorn binds to 0.0.0.0 and Render PORT')
check('Docker copies app and static assets', 'COPY app.py' in docker and 'COPY static' in docker, 'runtime image contains app.py and static/')
check('Docker excludes Rust and legacy source', 'COPY . .' not in docker and 'COPY legacy' not in docker and 'cargo build' not in docker, 'container does not build or launch Rust/legacy sources')
check('Procfile binds public port', '0.0.0.0:${PORT:-10000}' in proc and 'app:app' in proc, 'Procfile is valid for non-Docker Python hosts too')
check('Render uses Docker runtime', 'runtime: docker' in render and 'dockerfilePath: ./Dockerfile' in render, 'Render deploys the Python Dockerfile')
check('Render health check configured', 'healthCheckPath: /health' in render, 'Render polls /health')
check('Required runtime dependencies listed', all(x in req for x in ('Flask', 'gunicorn', 'psycopg[binary]', 'psycopg-pool')), 'Flask, Gunicorn and PostgreSQL driver dependencies declared')
try:
    production_routes = routes(app)
    legacy_routes = routes(legacy)
    check('Flask route/method parity', production_routes == legacy_routes and len({path for _, path in production_routes}) == 31,
          f'{len({path for _, path in production_routes})} distinct paths / {len(production_routes)} method-path pairs; legacy {len(legacy_routes)} pairs')
except Exception as exc:
    check('Flask route/method parity', False, f'AST parse failed: {type(exc).__name__}: {exc}')

for label, ok, detail in checks:
    print(('PASS' if ok else 'FAIL') + f': {label} — {detail}')
print(f'Runtime configuration checks: {sum(ok for _, ok, _ in checks)}/{len(checks)} passed')
sys.exit(0 if all(ok for _, ok, _ in checks) else 1)
