#!/usr/bin/env python3
"""Configure, diagnose, pilot, install or remove the UniFi IPTV workaround."""

import argparse
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
from shlex import quote
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile

sys.dont_write_bytecode = True
from verify_igmpv2_package import MANIFEST, SCRIPTS, verify_scripts


PACKAGE = Path(__file__).resolve().parent
APP = Path("/data/unifi-iptv-igmpv2")
UNITS = Path("/etc/systemd/system")
SENDER = "udr7_vdf_igmpv2_workaround.py"
CONFIG = "vdf-igmpv2.json"
MANAGER = "manage.py"
TRIAL = "vdf-igmpv2-trial"
INSTALLED = "unifi-iptv-igmpv2"
LAUNCHER = Path("/usr/local/bin") / INSTALLED
MARKER = ".managed-install"
SIGNATURE = "# Managed by UniFi IPTV IGMPv2 workaround\n"
VERIFY_ARGS = ("sha256sum", "--check", "--strict", "--quiet", MANIFEST)
VERIFY_COMMAND = " ".join(VERIFY_ARGS)


def read_settings(path, *, verify_bridge=False):
    from udr7_vdf_igmpv2_workaround import check_bridge, load_settings

    settings = load_settings(path)
    if verify_bridge:
        check_bridge(settings)
    return settings


def run(*command, capture=False, cwd=None):
    return subprocess.run(
        command, check=True, text=True, stdout=subprocess.PIPE if capture else None, timeout=30, cwd=cwd
    ).stdout


def systemctl(*args, capture=False):
    return run("systemctl", "--no-pager", *args, capture=capture)


def listed(name, command="list-units"):
    # Some systemd versions exit nonzero for a missing exact name in list-unit-files.
    patterns = () if command == "list-unit-files" else (name,)
    output = systemctl(command, "--no-legend", "--plain", "--all", *patterns, capture=True)
    return any(line.split()[:1] == [name] for line in output.splitlines())


def stop_trial():
    for suffix in (".timer", ".service"):
        unit = TRIAL + suffix
        if listed(unit):
            systemctl("stop", unit)


def exists(path):
    return path.exists() or path.is_symlink()


def confirm(prompt):
    return input(prompt).strip().lower() == "yes"


def prompt_settings(current=None):
    address_prompt = "IPv4 gateway of the dedicated TV-box LAN (UniFi Network > Settings > Networks)"
    address_default = str(current.source_ipv4) if current else ""
    if address_default:
        address_prompt += f" [{address_default}]"
    address = IPv4Address(input(address_prompt + ": ").strip() or address_default)
    rows = json.loads(run("ip", "-j", "-4", "addr", "show", "type", "bridge", capture=True))
    matches = {
        row["ifname"] for row in rows
        if any(info.get("local") == str(address) for info in row.get("addr_info", []))
    }
    if len(matches) != 1:
        raise RuntimeError("No unique Linux bridge owns that address. Check the IPTV LAN gateway, not the box or WAN IP.")
    default_interval = current.interval_seconds if current else 125
    interval = input(f"Seconds between queries [{default_interval}]: ").strip() or str(default_interval)
    if not interval.isascii() or not interval.isdecimal():
        raise ValueError("The interval must be a whole number of seconds.")
    lan = matches.pop()
    print(f"Selected {lan} at {address}, every {interval} seconds.")
    if not confirm("Is this the dedicated IPTV LAN? Type yes to save: "):
        return None
    values = {"interface": lan, "source_ipv4": str(address), "interval_seconds": int(interval)}
    return (json.dumps(values, indent=2) + "\n").encode("utf-8")


@contextmanager
def staged_file(path, content, mode=0o600):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        staged.write_bytes(content)
        staged.chmod(mode)
        yield staged
    finally:
        if staged.exists():
            staged.unlink()


def configure():
    if PACKAGE == APP:
        configure_installed()
        return
    if listed(TRIAL + ".timer") or listed(TRIAL + ".service"):
        raise RuntimeError("Stop the pilot before changing its settings: python3 manage.py stop-pilot")
    config = PACKAGE / CONFIG
    content = prompt_settings(read_settings(config) if config.is_file() else None)
    if content is None:
        print("Configuration not changed.")
        return
    with staged_file(config, content) as staged:
        read_settings(staged, verify_bridge=True)
        staged.replace(config)
    print(f"Saved {config}. Keep this file private.")


def checked_config(directory=None):
    config = (directory if directory is not None else PACKAGE) / CONFIG
    if not config.is_file():
        command = INSTALLED if config.parent == APP else "python3 manage.py"
        raise RuntimeError(f"No settings at {config}. Run {command} config first.")
    return read_settings(config, verify_bridge=True)


def pilot():
    if exists(APP) or any(unit_present(INSTALLED + suffix) for suffix in (".timer", ".service")):
        raise RuntimeError("An installation already exists. Do not run a pilot alongside it.")
    if listed(TRIAL + ".timer") or listed(TRIAL + ".service"):
        raise RuntimeError("A pilot already exists. Run python3 manage.py stop-pilot first.")
    settings = checked_config()
    run("systemd-run", f"--unit={TRIAL}", "--on-active=5s",
        f"--on-unit-active={settings.interval_seconds}s", "--timer-property=AccuracySec=1s",
        "--property=Type=oneshot", "--property=TimeoutStartSec=10s",
        f"--property=WorkingDirectory={PACKAGE}", "/bin/sh", "-c",
        f'{VERIFY_COMMAND} && exec "$@"', TRIAL, sys.executable,
        str(PACKAGE / SENDER), "--config", str(PACKAGE / CONFIG))
    print("Pilot started. Use python3 manage.py status to check for successful sends.")


def unit_present(name):
    return exists(UNITS / name) or listed(name, "list-unit-files") or listed(name)


def unit_files(interval):
    service = (f"{SIGNATURE}[Unit]\nDescription=Send one IGMPv2 General Query on the IPTV LAN\n"
               f"RequiresMountsFor={APP}\n\n[Service]\nType=oneshot\nTimeoutStartSec=10s\n"
               f"WorkingDirectory={APP}\nExecStartPre=/usr/bin/env {VERIFY_COMMAND}\n"
               f"ExecStart=/usr/bin/env python3 {APP / SENDER} --config {APP / CONFIG}\n")
    timer = (f"{SIGNATURE}[Unit]\nDescription=Refresh IPTV LAN IGMPv2 membership\n\n"
             f"[Timer]\nOnActiveSec=30s\nOnUnitActiveSec={interval}s\nAccuracySec=1s\n\n"
             "[Install]\nWantedBy=timers.target\n")
    return {INSTALLED + ".service": service, INSTALLED + ".timer": timer}


def launcher_body():
    return (f'#!/bin/sh\n{SIGNATURE}cd {quote(str(APP))} || exit 1\n'
            f'{VERIFY_COMMAND} || exit 1\n'
            f'exec /usr/bin/env python3 {quote(str(APP / MANAGER))} "$@"\n')


def require_managed_app():
    marker = APP / MARKER
    if APP.is_symlink() or marker.is_symlink() or not marker.is_file() or marker.read_text() != SIGNATURE:
        raise RuntimeError(f"{APP} is not a recognized installation; nothing changed.")


def managed_unit(name):
    path = UNITS / name
    return not path.is_symlink() and path.is_file() and path.read_text().startswith(SIGNATURE)


def require_installed_units():
    require_managed_app()
    for suffix in (".timer", ".service"):
        name = INSTALLED + suffix
        if not managed_unit(name):
            raise RuntimeError(f"{name} is missing or not a recognized managed unit.")


def configure_installed():
    require_installed_units()
    config = APP / CONFIG
    content = prompt_settings(read_settings(config))
    if content is None:
        print("Configuration not changed.")
        return
    timer = UNITS / (INSTALLED + ".timer")
    service = INSTALLED + ".service"
    with staged_file(config, content) as new_config:
        settings = read_settings(new_config, verify_bridge=True)
        new_timer = unit_files(settings.interval_seconds)[timer.name].encode("ascii")
        with ExitStack() as files:
            updated_timer = files.enter_context(staged_file(timer, new_timer, 0o644))
            previous_config = files.enter_context(staged_file(config, config.read_bytes()))
            previous_timer = files.enter_context(staged_file(timer, timer.read_bytes(), 0o644))
            active = systemctl("show", "--property=ActiveState", "--value", timer.name, capture=True).strip()
            was_running = active == "active"
            try:
                systemctl("stop", timer.name, service)
                new_config.replace(config)
                updated_timer.replace(timer)
                systemctl("daemon-reload")
                if was_running:
                    systemctl("start", timer.name)
            except (OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
                try:
                    previous_config.replace(config)
                    previous_timer.replace(timer)
                    systemctl("daemon-reload")
                    if was_running:
                        systemctl("restart", timer.name)
                except (OSError, subprocess.SubprocessError) as rollback_error:
                    raise RuntimeError(
                        f"Could not apply settings ({error}); rollback also failed ({rollback_error}). "
                        f"Check {config} and {timer} before restarting."
                    ) from rollback_error
                print("Previous configuration restored.", file=sys.stderr)
                raise
    print(f"Saved {config}. " + ("Timer resumed." if was_running else f"Run {INSTALLED} restart to start the timer."))


def restart():
    require_installed_units()
    verify_scripts(APP)
    checked_config(APP)
    systemctl("restart", INSTALLED + ".timer")
    print(f"Workaround timer restarted. Run {INSTALLED} status to check the next send.")


def stop():
    require_installed_units()
    systemctl("stop", INSTALLED + ".timer", INSTALLED + ".service")
    print(f"Stopped for this boot; startup settings are unchanged. Run {INSTALLED} restart to resume now.")


def install():
    settings = checked_config()
    if listed(TRIAL + ".timer") or listed(TRIAL + ".service"):
        raise RuntimeError("Stop the pilot before installing: python3 manage.py stop-pilot")
    files = unit_files(settings.interval_seconds)
    if exists(APP) or any(unit_present(name) for name in files):
        raise RuntimeError("An installation or a conflicting unit already exists; nothing overwritten.")
    if exists(LAUNCHER):
        raise RuntimeError(f"{LAUNCHER} already exists; nothing overwritten.")
    existing_command = shutil.which(INSTALLED)
    if existing_command:
        raise RuntimeError(f"{existing_command} already provides {INSTALLED}; nothing overwritten.")
    if not APP.parent.is_dir() or not UNITS.is_dir():
        raise RuntimeError("Expected /data and /etc/systemd/system on the gateway.")
    print(f"Install for startup at boot on {settings.interface}, every {settings.interval_seconds} seconds.")
    if not confirm("Did the pilot pass? Type yes to install: "):
        print("Installation canceled.")
        return

    verify_scripts(PACKAGE)
    APP.mkdir(mode=0o700)
    try:
        (APP / MARKER).write_text(SIGNATURE, encoding="ascii")
        for name in (*SCRIPTS, MANIFEST, CONFIG):
            shutil.copyfile(PACKAGE / name, APP / name)
            (APP / name).chmod(0o600)
        verify_scripts(APP)
        for name, content in files.items():
            with (UNITS / name).open("x", encoding="ascii") as unit:
                unit.write(content)
            (UNITS / name).chmod(0o644)
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        with LAUNCHER.open("x", encoding="ascii") as launcher:
            launcher.write(launcher_body())
        LAUNCHER.chmod(0o755)
        systemctl("daemon-reload")
        systemctl("enable", "--now", INSTALLED + ".timer")
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Installation incomplete. Run python3 manage.py uninstall to clean up managed files.", file=sys.stderr)
        raise
    command = INSTALLED if shutil.which(INSTALLED) == str(LAUNCHER) else str(LAUNCHER)
    print(f"Installed. Wait 30 seconds, then run {command} status.")


def uninstall():
    names = (INSTALLED + ".timer", INSTALLED + ".service")
    if not exists(APP) and not exists(LAUNCHER) and not any(unit_present(name) for name in names):
        print("No installation found.")
        return
    require_managed_app()
    if exists(LAUNCHER) and (LAUNCHER.is_symlink() or not LAUNCHER.is_file() or LAUNCHER.read_text() != launcher_body()):
        raise RuntimeError(f"{LAUNCHER} is not the managed launcher; nothing removed.")
    allowed = {MARKER, CONFIG, MANIFEST, *SCRIPTS}
    unexpected = {entry.name for entry in APP.iterdir()} - allowed
    if unexpected:
        raise RuntimeError(f"Unexpected files in {APP}: {', '.join(sorted(unexpected))}; nothing removed.")
    for name in names:
        path = UNITS / name
        if (exists(path) and not managed_unit(name)) or (not exists(path) and unit_present(name)):
            raise RuntimeError(f"{name} is not a recognized managed unit; nothing removed.")
    if not confirm("Remove the installed workaround and its saved config? Type yes: "):
        print("Removal canceled.")
        return
    timer = UNITS / names[0]
    if timer.exists():
        systemctl("disable", "--now", timer.name)
    for name in names:
        if listed(name):
            systemctl("stop", name)
        path = UNITS / name
        if path.exists():
            path.unlink()
    systemctl("daemon-reload")
    if exists(LAUNCHER):
        LAUNCHER.unlink()
    for name in (CONFIG, MANIFEST, *SCRIPTS, MARKER):
        path = APP / name
        if exists(path):
            path.unlink()
    APP.rmdir()
    print("Uninstalled. The pilot is managed separately with stop-pilot.")


def show_settings(settings):
    print(f"Saved IPTV bridge: {settings.interface} ({settings.source_ipv4})")
    print(f"Query interval: {settings.interval_seconds} seconds")


def doctor():
    version = systemctl("show", "--property=Version", "--value", capture=True).strip()
    if not version:
        raise RuntimeError("Could not query the running systemd manager.")
    print(f"Python: {sys.version.split()[0]}; systemd: {version}")
    try:
        run(*VERIFY_ARGS, cwd=PACKAGE)
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            "sha256sum could not verify the release with --check --strict --quiet. "
            "Check the gateway's sha256sum support and use an intact package."
        ) from error
    print("SHA-256: all scripts match the manifest.")
    settings = checked_config()
    show_settings(settings)
    print("Bridge and source address verified. No query sent or settings changed.")


def status():
    installed = PACKAGE == APP
    name = INSTALLED if installed else TRIAL
    timer, service = name + ".timer", name + ".service"
    print("Workaround: " + ("installed" if installed else "temporary pilot"))
    config = PACKAGE / CONFIG
    if config.is_file():
        try:
            show_settings(read_settings(config))
        except (OSError, ValueError) as error:
            print(f"Cannot read saved settings at {config}: {error}", file=sys.stderr)
    else:
        print(f"No saved settings at {config}.")

    print("\nSchedule (see NEXT):", flush=True)
    systemctl("list-timers", "--all", "--full", timer)
    if installed:
        print("\nStartup at boot:", flush=True)
        systemctl("list-unit-files", timer)
    if listed(service):
        result = systemctl("show", "--property=Result", "--value", service, capture=True).strip()
        if not result:
            raise RuntimeError(f"Could not read the result for {service}.")
        if result != "success":
            print(f"\nSender FAILED ({result}). A listed timer does not mean queries are being sent.")
        else:
            print("\nNo failure reported by systemd for the sender. Check the log for a confirmed send.")
    else:
        print("\nThe sender service is not currently loaded. Check the log for previous sends.")

    recent = run("journalctl", "-b", "-u", service, "-n", "15", "--output=short-iso", "--no-pager", capture=True)
    last_send = next((line for line in reversed(recent.splitlines())
                      if "]: Sent IGMPv2 General Query on " in line), None)
    print(f"Last successful send in the recent log: {last_send or 'none found'}")
    print("\nRecent sender log (this boot):")
    print(recent.strip() or "No journal entries returned.")


def main():
    actions = {
        "config": configure, "configure": configure, "pilot": pilot, "status": status,
        "stop-pilot": stop_trial, "install": install, "uninstall": uninstall,
        "restart": restart, "stop": stop, "doctor": doctor,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    args = parser.parse_args()
    try:
        verify_scripts(PACKAGE)
        if sys.version_info < (3, 7):
            raise RuntimeError("Python 3.7 or later is required.")
        if sys.platform != "linux" or os.geteuid() != 0:
            raise RuntimeError("Run this helper from the gateway's root SSH shell.")
        if Path("/proc/1/comm").read_text().strip() != "systemd":
            raise RuntimeError("Run on the UniFi OS host, with systemd as PID 1.")
        actions[args.action]()
    except (OSError, ValueError, RuntimeError, EOFError, KeyboardInterrupt, subprocess.SubprocessError) as error:
        print(f"Workaround {args.action} stopped: {error or 'canceled'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
