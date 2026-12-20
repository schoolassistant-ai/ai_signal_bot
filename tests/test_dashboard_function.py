"""A35: runs the dashboard Function's JS tests (Access JWT, HMAC, staleness) with Node, plus one body signed by the Python exporter so both sides
agree on the format. Skipped only when Node >= 18 is not installed (GitHub runners have it). No network: the test replaces fetch."""
import os
import shutil
import subprocess

import pytest

import status_export as se

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _node():
    node = shutil.which('node')
    if not node:
        return None
    try:
        major = int(subprocess.run([node, '--version'], capture_output=True, text=True, timeout=30).stdout.strip().lstrip('v').split('.')[0])
    except Exception:  # noqa: BLE001
        return None
    return node if major >= 18 else None


def test_function_gates(tmp_path):
    node = _node()
    if node is None:
        pytest.skip('node >= 18 not installed')
    from tests.test_status_export import _build
    body = tmp_path / 'body.json'
    body.write_bytes(se.sign(_build(), 'k123'))
    r = subprocess.run([node, os.path.join(ROOT, 'dashboard', 'tests', 'function.test.mjs'), str(body)], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'PASSED' in r.stdout and 'FAIL ' not in r.stdout


def test_widget_function_gates():
    node = _node()
    if node is None:
        pytest.skip('node >= 18 not installed')
    r = subprocess.run([node, os.path.join(ROOT, 'dashboard', 'tests', 'widget.test.mjs')], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert r.returncode == 0 and 'checks OK' in r.stdout, r.stdout + r.stderr
