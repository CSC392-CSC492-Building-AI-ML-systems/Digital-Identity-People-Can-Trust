#!/usr/bin/env python3
"""Launch the whole project for grading with one command (macOS, Linux, Windows).

The only prerequisite is Python 3.10+ (3.13 recommended):
    python3 full_startup.py        macOS / Linux
    py full_startup.py             Windows (or double-click this file)

By default the site listens on the local network so a phone can scan the
QR code; open the printed "Open this" address on the computer.

Options: --local  --skip-tests  --recreate-venv   (see --help)

Steps:
  1. Check Python, and Node.js 20+ (offers to install Node with Homebrew on
     macOS or winget on Windows if it is missing).
  2. Build .venv and install Python packages from requirements.txt.
  3. Install the demo UI's npm packages (npm ci).
  4. Run the zkp unit tests (failures are reported, not fatal).
  5. Check that the model's population file exists.
  6. Start the population FL server, the Flask API, and the demo UI.
  7. Smoke-test the API, print the URLs, and stop everything on Ctrl+C.

Logs are written to ./logs/. Uses only the Python standard library.
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
LOG_DIR = ROOT / "logs"
FRONTEND = ROOT / "frontend_ui"
DEFAULT_APP_PORT = 5050  # app.py uses the same default when configs.py has no APP_SERVER_PORT
MIN_NODE_MAJOR = 20
MIN_PYTHON = (3, 10)
TESTED_PYTHON = ((3, 11), (3, 13))  # inclusive range the team has run
# import name -> pip package, for everything app.py, zkp/ and the model import directly
CORE_PACKAGES = {
    "flask": "flask",
    "numpy": "numpy",
    "cryptography": "cryptography",
    "PIL": "Pillow",
    "zxingcpp": "zxing-cpp",
}
IS_WINDOWS = os.name == "nt"
ANSI = re.compile(r"\x1b\[[0-9;]*m")

if IS_WINDOWS:
    os.system("")  # turn on ANSI escape handling in the Windows console
try:
    sys.stdout.reconfigure(errors="replace")
except AttributeError:
    pass


def say(text):
    print(f"\n\033[1m==> {text}\033[0m", flush=True)


def ok(text):
    print(f"    \033[32m[ok]\033[0m {text}", flush=True)


def warn(text):
    print(f"    \033[33m[!!]\033[0m {text}", flush=True)


def die(text):
    print(f"\n\033[31m[x] {text}\033[0m", file=sys.stderr, flush=True)
    raise SystemExit(1)


def ask(question):
    """Yes/no prompt. Returns False when nobody can answer (no terminal)."""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        reply = input(f"    {question} [Y/n] ").strip().lower()
    except EOFError:
        return False
    return reply in ("", "y", "yes")


def add_to_path(directory):
    """Make a just-installed tool visible to this process and its children."""
    if directory and Path(directory).is_dir():
        os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")


def child_env():
    """Environment for every child: the project root on the import path, no colours."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT)] + ([existing] if existing else []))
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_COLOR"] = "1"  # keeps Vite's log free of colour codes (they break URL parsing)
    env.pop("FLASK_DEBUG", None)
    return env


# ---------------------------------------------------------- Python venv
def venv_python():
    """Path of the interpreter inside .venv on this operating system."""
    if IS_WINDOWS:
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def check_python_version():
    version = sys.version_info[:2]
    if version < MIN_PYTHON:
        die(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ is required; this is {sys.version.split()[0]}. "
            "Install Python 3.13 from https://www.python.org/downloads/")
    low, high = TESTED_PYTHON
    if not low <= version <= high:
        warn(f"Python {version[0]}.{version[1]} works but the team tested {low[0]}.{low[1]}-{high[0]}.{high[1]}. "
             "If a package fails to install, use Python 3.13.")
    else:
        ok(f"Python {sys.version.split()[0]}")


def venv_works(python):
    if not python.exists():
        return False
    result = subprocess.run([str(python), "-c", "import sys, pip"], capture_output=True, text=True)
    return result.returncode == 0


def pip_install(python, *args):
    command = [str(python), "-m", "pip", "install", "--quiet", *args]
    if subprocess.run(command).returncode != 0:
        die(f"pip failed: {' '.join(command)}")


def missing_modules(python):
    check = (
        "import importlib.util, json\n"
        f"mods = {list(CORE_PACKAGES)!r}\n"
        "print(json.dumps([m for m in mods if importlib.util.find_spec(m) is None]))\n"
    )
    result = subprocess.run([str(python), "-c", check], capture_output=True, text=True)
    if result.returncode != 0:
        die("Could not inspect the virtual environment:\n" + result.stderr)
    return json.loads(result.stdout.strip() or "[]")


def ensure_venv(recreate=False):
    """Create or repair .venv, install the Python packages, and return its python path."""
    say("Preparing Python environment (.venv)")
    python = venv_python()

    if recreate and VENV_DIR.exists():
        shutil.rmtree(VENV_DIR)
        ok("Removed old .venv")

    if not venv_works(python):
        if VENV_DIR.exists():
            shutil.rmtree(VENV_DIR)  # half-built, or copied from another OS
        print("    Creating .venv", flush=True)
        for attempt in (1, 2):
            try:
                venv.EnvBuilder(with_pip=True, clear=True).create(VENV_DIR)
                break
            except (subprocess.CalledProcessError, OSError) as exc:
                shutil.rmtree(VENV_DIR, ignore_errors=True)
                if not sys.platform.startswith("linux"):
                    die(f"Could not create .venv: {exc}")
                # Debian/Ubuntu ship Python without the venv module.
                ver = f"{sys.version_info[0]}.{sys.version_info[1]}"
                package = f"python{ver}-venv"
                if (attempt == 1 and shutil.which("apt-get")
                        and ask(f"Python's venv module is missing. Install {package} with apt (needs sudo)?")
                        and subprocess.run(["sudo", "apt-get", "install", "-y", package]).returncode == 0):
                    continue
                die(f"Could not create .venv: {exc}\nInstall the venv module first, for example: "
                    f"sudo apt install {package}")
        ok("Created .venv")
    else:
        ok("Reusing existing .venv")

    upgrade = [str(python), "-m", "pip", "install", "--quiet", "--upgrade", "pip"]
    if subprocess.run(upgrade).returncode != 0:
        warn("Could not upgrade pip; continuing with the bundled version")

    if REQUIREMENTS.exists():
        print("    Installing requirements.txt (the first run can take a few minutes)", flush=True)
        pip_install(python, "-r", str(REQUIREMENTS))
        ok("Installed requirements.txt")
    else:
        warn("requirements.txt not found; installing core packages only")

    missing = missing_modules(python)
    if missing:
        packages = [CORE_PACKAGES[m] for m in missing]
        warn(f"requirements.txt does not provide: {', '.join(packages)}. Installing them now.")
        pip_install(python, *packages)
        missing = missing_modules(python)
        if missing:
            die(f"These packages still cannot be imported: {', '.join(missing)}")
    ok("Core packages import correctly: " + ", ".join(CORE_PACKAGES.values()))
    return python


# ------------------------------------------------------------ processes
class Services:
    """Starts background services in their own process group and stops them all."""

    def __init__(self):
        self.procs = []  # (name, Popen, log handle)

    def start(self, name, command, log_path, cwd=ROOT):
        log = open(log_path, "w", encoding="utf-8", errors="replace")
        kwargs = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen([str(c) for c in command], cwd=str(cwd), env=child_env(),
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
        self.procs.append((name, proc, log))
        return proc

    def stop_all(self):
        if not self.procs:
            return
        say("Stopping services")
        for name, proc, _ in self.procs:
            if proc.poll() is None:
                if IS_WINDOWS:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True)
                else:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
        deadline = time.time() + 8
        for name, proc, log in self.procs:
            try:
                proc.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                if not IS_WINDOWS:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.wait()
            log.close()
        self.procs = []
        ok("All services stopped.")


def tail(path, lines=15):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join("        " + line for line in text[-lines:])


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))  # no packet is sent
            return sock.getsockname()[0]
        except OSError:
            return None


# ---------------------------------------------------------------- steps
def find_node():
    """Return (npm path, version string) if Node.js 20+ and npm are available, else (None, version)."""
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm:
        return None, None
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    match = re.match(r"v?(\d+)", version)
    if not match or int(match.group(1)) < MIN_NODE_MAJOR:
        return None, version
    return npm, version


def install_node():
    """Offer to install Node.js LTS with the platform's package manager."""
    if sys.platform == "darwin":
        brew = shutil.which("brew") or next(
            (b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(b).exists()), None)
        if not brew:
            warn("Homebrew is not installed (https://brew.sh), so Node.js cannot be installed automatically.")
            return
        if ask("Install Node.js (LTS) with Homebrew?"):
            if subprocess.run([brew, "install", "node"]).returncode == 0:
                add_to_path(Path(brew).parent)
    elif IS_WINDOWS:
        if not shutil.which("winget"):
            warn("winget is not available, so Node.js cannot be installed automatically.")
            return
        if ask("Install Node.js LTS with winget?"):
            command = ["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS",
                       "--accept-package-agreements", "--accept-source-agreements"]
            if subprocess.run(command).returncode == 0:
                # winget updates PATH for new terminals only; add the default folder for this run.
                add_to_path(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs")
    else:
        warn("Linux distro packages are often too old. The easiest route is nvm "
             "(https://github.com/nvm-sh/nvm), then: nvm install --lts")


def check_node():
    say("Checking Node.js")
    npm, version = find_node()
    if not npm:
        warn(f"Node.js {version} is too old; Vite needs {MIN_NODE_MAJOR}+." if version
             else f"Node.js {MIN_NODE_MAJOR}+ and npm were not found.")
        install_node()
        npm, version = find_node()
    if not npm:
        die(f"Install Node.js {MIN_NODE_MAJOR}+ (LTS) from https://nodejs.org, open a new terminal, "
            "and run this again.")
    ok(f"Node {version}")
    return npm


def install_frontend(npm):
    say("Installing demo UI packages (frontend_ui)")
    if not (FRONTEND / "package.json").exists():
        die("frontend_ui/package.json not found.")
    # Always reinstall: the committed node_modules holds macOS-only binaries.
    command = [npm, "ci" if (FRONTEND / "package-lock.json").exists() else "install",
               "--no-audit", "--no-fund", "--loglevel=error"]
    log_path = LOG_DIR / "frontend_install.log"
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        result = subprocess.run(command, cwd=str(FRONTEND), stdout=log, stderr=subprocess.STDOUT, env=child_env())
    if result.returncode != 0:
        die(f"npm install failed - see logs/frontend_install.log\n{tail(log_path)}")
    ok("Installed frontend packages")


def read_app_port(python):
    code = f"from modelVF import configs; print(getattr(configs, 'APP_SERVER_PORT', {DEFAULT_APP_PORT}))"
    result = subprocess.run([str(python), "-c", code],
                            cwd=str(ROOT), env=child_env(), capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip().isdigit():
        die("Could not read APP_SERVER_PORT from modelVF/configs.py:\n" + result.stderr)
    return int(result.stdout.strip())


def run_tests(python):
    say("Running zkp unit tests")
    log_path = LOG_DIR / "tests.log"
    attempts = [
        (ROOT, ["-m", "unittest", "zkp.tests.zkp_util_test", "zkp.tests.user_identaty_util_test", "-v"]),
        (ROOT / "zkp", ["-m", "unittest", "tests.zkp_util_test", "tests.user_identaty_util_test", "-v"]),
    ]
    for cwd, args in attempts:
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            result = subprocess.run([str(python), *args], cwd=str(cwd), env=child_env(),
                                    stdout=log, stderr=subprocess.STDOUT)
        if result.returncode == 0:
            ok("All tests passed (logs/tests.log)")
            return
    warn("Some tests failed - see logs/tests.log. Continuing with launch.")


def check_population(python):
    say("Checking the model's population file")
    code = "from modelVF import configs; print(configs.OWNER_POPULATION_PATH)"
    result = subprocess.run([str(python), "-c", code], cwd=str(ROOT), env=child_env(),
                            capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        die("Could not read OWNER_POPULATION_PATH from modelVF/configs.py:\n" + result.stderr)
    path = Path(result.stdout.strip())
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        die(f"The population file {path} is missing. The API cannot monitor play without it; "
            "generate it with the model team's script, then run this again.")
    ok(f"Population file found ({path.relative_to(ROOT) if path.is_relative_to(ROOT) else path})")


def wait_for_api(proc, url, seconds=90):
    for _ in range(seconds):
        if proc.poll() is not None:
            die(f"Flask API exited during start-up - see logs/app.log\n{tail(LOG_DIR / 'app.log')}")
        try:
            request = urllib.request.Request(url + "/api/verification/sessions", data=b"", method="POST")
            with urllib.request.urlopen(request, timeout=3) as response:
                if response.status == 201:
                    return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(1)
    die(f"Flask API did not respond within {seconds} s - see logs/app.log")


def wait_for_ui(proc, log_path, seconds=90):
    pattern = re.compile(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?/?")
    for _ in range(seconds):
        if proc.poll() is not None:
            die(f"Demo UI exited - see logs/frontend.log\n{tail(log_path)}")
        text = ANSI.sub("", Path(log_path).read_text(encoding="utf-8", errors="replace"))
        match = pattern.search(text)
        if match:
            return match.group(0)
        time.sleep(1)
    die(f"Demo UI did not report its URL within {seconds} s - see logs/frontend.log")


def main():
    parser = argparse.ArgumentParser(description="Set up and launch the full project.")
    parser.add_argument("--local", action="store_true",
                        help="listen on this computer only (no phone scanning)")
    parser.add_argument("--lan", action="store_true", help=argparse.SUPPRESS)  # old flag; now the default
    parser.add_argument("--skip-tests", action="store_true", help="do not run the unit tests")
    parser.add_argument("--recreate-venv", action="store_true", help="rebuild .venv from scratch")
    args = parser.parse_args()
    host = "127.0.0.1" if args.local else "0.0.0.0"
    LOG_DIR.mkdir(exist_ok=True)

    # Closing the terminal (SIGHUP) or a kill (SIGTERM) shuts down like Ctrl+C,
    # so no service is left running in the background.
    def _interrupt(_signum, _frame):
        raise KeyboardInterrupt
    for name in ("SIGHUP", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)

    say("Checking Python")
    check_python_version()
    npm = check_node()
    python = ensure_venv(recreate=args.recreate_venv)
    port = read_app_port(python)
    ok(f"API port from modelVF/configs.py: {port}")
    install_frontend(npm)
    if not args.skip_tests:
        run_tests(python)
    check_population(python)

    services = Services()
    try:
        say("Starting population FL server")
        fl_script = ROOT / "modelVF" / "federated_learning" / "population_fl_server.py"
        fl_log = LOG_DIR / "population_fl.log"
        if not fl_script.is_file():
            # FL is optional at runtime: the API falls back to the base population.
            warn("modelVF/federated_learning/population_fl_server.py not found; "
                 "the API will use the base population only.")
        else:
            fl = services.start("population_fl", [python, str(fl_script)], fl_log)
            time.sleep(0.8)
            if fl.poll() is not None:
                # Something is wrong with the FL server itself, so say so loudly.
                die(f"Population FL server exited during start-up - see logs/population_fl.log\n"
                    f"{tail(fl_log)}")
            ok("Population FL server running (logs/population_fl.log)")

        say(f"Starting Flask API on {host}:{port}")
        # Flask CLI with debugger and reloader off (app.py's debug=True is for development only).
        api = services.start("api", [python, "-m", "flask", "--app", "app", "run", "--host", host,
                                     "--port", str(port), "--no-reload", "--no-debugger"],
                             LOG_DIR / "app.log")
        api_url = f"http://127.0.0.1:{port}"
        wait_for_api(api, api_url)
        ok("API smoke test passed (POST /api/verification/sessions returned 201)")

        say("Starting demo UI")
        ui_log = LOG_DIR / "frontend.log"
        ui = services.start("frontend", [npm, "run", "dev", "--", "--host", host], ui_log, cwd=FRONTEND)
        ui_url = wait_for_ui(ui, ui_log)
        ok("Demo UI running")

        say("Everything is running")
        ip = lan_ip() if not args.local else None
        ui_port = re.search(r":(\d+)", ui_url)
        if ip and ui_port:
            network_url = f"http://{ip}:{ui_port.group(1)}/"
            print(f"    Open this    \033[1m{network_url}\033[0m  (on this computer; the QR code appears there)")
            print("                 Your phone must be on the same Wi-Fi. Campus Wi-Fi often blocks")
            print("                 phone-to-laptop connections; a phone hotspot works.")
        else:
            print(f"    Demo UI      {ui_url}")
            if not args.local:
                warn("No network connection found, so a phone cannot scan the QR code.")
        print(f"    API          {api_url}")
        print(f"    Logs         {LOG_DIR}")
        print("\n    Press Ctrl+C to stop all services.", flush=True)

        while True:
            time.sleep(1)
            if api.poll() is not None:
                die(f"Flask API stopped unexpectedly - see logs/app.log\n{tail(LOG_DIR / 'app.log')}")
            if ui.poll() is not None:
                die(f"Demo UI stopped unexpectedly - see logs/frontend.log\n{tail(ui_log)}")
    except KeyboardInterrupt:
        print()
    finally:
        services.stop_all()


if __name__ == "__main__":
    try:
        main()
    except SystemExit as exc:
        # Keep a double-clicked window open on Windows so the error can be read.
        if exc.code not in (0, None) and IS_WINDOWS and sys.stdin and sys.stdin.isatty():
            input("\nPress Enter to close this window...")
        raise