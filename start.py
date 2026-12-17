"""Set up and start the local demo API and its admin/debug UI."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import venv
import webbrowser

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
DASHBOARD = ROOT / 'dashboard'


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('Port muss eine Zahl sein') from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError('Port muss zwischen 1 und 65535 liegen')
    return port


def ensure_free(port: int) -> None:
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', port))
        except OSError as exc:
            raise RuntimeError(f'Port {port} ist nicht verfügbar: {exc}') from None


def wait_ready(process: subprocess.Popen, url: str, label: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f'{label} wurde unerwartet beendet (Exit {process.returncode}).')
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=0.5) as response:
                if response.status == 200 and process.poll() is None:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    raise RuntimeError(f'{label} ist nicht rechtzeitig erreichbar: {url}')


def find_node_bin() -> Path | None:
    """Locate a Vite-compatible Node/npm, including common macOS nvm setups."""
    candidates = []
    node = shutil.which('node')
    npm = shutil.which('npm')
    if node and npm and Path(node).parent == Path(npm).parent:
        candidates.append(Path(node).parent)
    nvm = Path.home() / '.nvm' / 'versions' / 'node'
    if nvm.is_dir():
        def key(path):
            try:
                return tuple(int(part) for part in path.name.removeprefix('v').split('.'))
            except ValueError:
                return (0,)
        candidates.extend(p / 'bin' for p in sorted(nvm.iterdir(), key=key, reverse=True))
    candidates.extend([Path('/opt/homebrew/opt/node/bin'), Path('/usr/local/opt/node/bin')])
    for directory in candidates:
        node_file = directory / ('node.exe' if os.name == 'nt' else 'node')
        npm_file = directory / ('npm.cmd' if os.name == 'nt' else 'npm')
        if not node_file.is_file() or not npm_file.is_file():
            continue
        try:
            version = subprocess.run([str(node_file), '--version'], capture_output=True, text=True,
                                     timeout=5, check=True).stdout.strip().removeprefix('v')
            major, minor = (int(part) for part in version.split('.')[:2])
            if (major == 20 and minor >= 19) or (major == 22 and minor >= 12) or major > 22:
                return directory
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def setup_dashboard(*, skip_install: bool) -> None:
    """Build once per normal start; skip-install can use an existing bundle."""
    if skip_install:
        if not (DASHBOARD / 'dist' / 'index.html').is_file():
            print('Kein React-Build vorhanden; die bisherige Oberfläche wird verwendet. '
                  'Ohne --skip-install starten, um React einzurichten.', flush=True)
        return
    if not (DASHBOARD / 'package-lock.json').is_file():
        raise RuntimeError('Dashboard-Lockfile fehlt; React-Einrichtung nicht möglich.')
    directory = find_node_bin()
    if directory is None:
        raise RuntimeError('Node.js (20.19+ oder 22.12+) und npm werden für das Dashboard benötigt. '
                           'Installiere Node.js oder starte mit --skip-install die bisherige Oberfläche.')
    npm = directory / ('npm.cmd' if os.name == 'nt' else 'npm')
    # A frontend dependency installation has no reason to access live secrets.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('GITHUB_', 'AIHUB_'))
           and not key.upper().endswith(('_TOKEN', '_API_KEY', '_SECRET', '_PASSWORD'))}
    # npm lifecycle scripts need the system shell even when launched from a
    # restricted GUI/agent PATH. Retain the caller's PATH and add OS defaults.
    env['PATH'] = os.pathsep.join((str(directory), env.get('PATH', ''), os.defpath))
    env['CI'] = '1'
    print('Installiere React-/Kibo-UI-Abhängigkeiten …', flush=True)
    subprocess.run([str(npm), 'ci', '--no-audit', '--no-fund'], cwd=DASHBOARD, env=env, check=True)
    print('Erstelle das Dashboard …', flush=True)
    subprocess.run([str(npm), 'run', 'build'], cwd=DASHBOARD, env=env, check=True)
    if not (DASHBOARD / 'dist' / 'index.html').is_file():
        raise RuntimeError('Dashboard-Build ist unvollständig.')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-port', type=port_number, default=18765)
    parser.add_argument('--ui-port', type=port_number, default=8766)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--skip-install', action='store_true', help='Installation und Build überspringen (bestehendes .venv und ggf. Dashboard-Build nutzen)')
    args = parser.parse_args()
    processes = []
    try:
        if args.api_port == args.ui_port:
            raise RuntimeError('API und UI benötigen unterschiedliche Ports.')
        ensure_free(args.api_port)
        ensure_free(args.ui_port)
        if not VENV_PYTHON.exists():
            if args.skip_install:
                raise RuntimeError('.venv fehlt; ohne --skip-install erneut starten.')
            print('Erstelle virtuelle Umgebung …', flush=True)
            venv.create(ROOT / '.venv', with_pip=True)
        if not args.skip_install:
            print('Installiere Projektabhängigkeiten …', flush=True)
            # An existing environment may have been created without pip (e.g. by uv).
            if subprocess.run([str(VENV_PYTHON), '-m', 'pip', '--version'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                subprocess.run([str(VENV_PYTHON), '-m', 'ensurepip', '--upgrade'], check=True)
            subprocess.run([str(VENV_PYTHON), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)
        setup_dashboard(skip_install=args.skip_install)
        env = os.environ.copy()
        env['DEMO_API_KEY'] = env.get('DEMO_API_KEY') or secrets.token_urlsafe(32)
        env['DEMO_API_URL'] = f'http://127.0.0.1:{args.api_port}'
        # The unrelated demo API has no reason to receive live credentials.
        api_env = {key: value for key, value in env.items()
                   if not key.startswith(('GITHUB_', 'AIHUB_')) and key not in {'GH_TOKEN'}}
        api = subprocess.Popen([str(VENV_PYTHON), '-u', str(ROOT / 'api.py'), '--port', str(args.api_port)], cwd=ROOT, env=api_env)
        processes.append(api)
        wait_ready(api, env['DEMO_API_URL'] + '/utcp', 'API')
        ui = subprocess.Popen([str(VENV_PYTHON), '-u', str(ROOT / 'admin_ui.py'), '--port', str(args.ui_port)], cwd=ROOT, env=env)
        processes.append(ui)
        url = f'http://127.0.0.1:{args.ui_port}/'
        wait_ready(ui, url, 'Admin-/Debug-UI')
        print(f'\nAdmin-/Debug-UI: {url}\nAPI: {env["DEMO_API_URL"]}\nBeenden: Ctrl+C', flush=True)
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                print('Browser konnte nicht geöffnet werden; URL bitte manuell öffnen.', flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(0.25)
        failed = next(p for p in processes if p.poll() is not None)
        raise RuntimeError(f'Ein Dienst wurde unerwartet beendet (Exit {failed.returncode}).')
    except KeyboardInterrupt:
        print('\nBeende Dienste …', flush=True)
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'Start fehlgeschlagen: {exc}', file=sys.stderr, flush=True)
        return 1
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for process in reversed(processes):
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    raise SystemExit(main())
