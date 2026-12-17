"""The dashboard installer works with a restricted launcher environment."""
import os
from pathlib import Path

import start


def test_dashboard_install_retains_system_path_and_excludes_secrets(tmp_path, monkeypatch):
    dashboard = tmp_path / 'dashboard'
    (dashboard / 'dist').mkdir(parents=True)
    (dashboard / 'package-lock.json').write_text('{}')
    (dashboard / 'dist' / 'index.html').write_text('built')
    monkeypatch.setattr(start, 'DASHBOARD', dashboard)
    monkeypatch.setattr(start, 'find_node_bin', lambda: Path('/node/bin'))
    monkeypatch.setenv('PATH', '/limited')
    monkeypatch.setenv('GITHUB_TOKEN', 'secret')
    calls = []
    monkeypatch.setattr(start.subprocess, 'run', lambda *args, **kwargs: calls.append((args, kwargs)))
    start.setup_dashboard(skip_install=False)
    assert len(calls) == 2
    env = calls[0][1]['env']
    assert env['PATH'].split(os.pathsep) == ['/node/bin', '/limited', *os.defpath.split(os.pathsep)]
    assert 'GITHUB_TOKEN' not in env
