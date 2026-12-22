import os
import plistlib
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "fetch.py"
LABEL = "com.job-hunt.fetch"
HOURS = (9, 21)


def mac_plist(python: Path) -> dict:
    log = str(Path.home() / "Library/Logs/job-hunt.log")
    certificates = os.environ.get("SSL_CERT_FILE")
    return {
        "Label": LABEL, "ProgramArguments": [str(python), str(SCRIPT)], "StandardOutPath": log, "StandardErrorPath": log,
        "StartCalendarInterval": [{"Hour": hour, "Minute": 0} for hour in HOURS],
        "EnvironmentVariables": {"SSL_CERT_FILE": certificates} if certificates else {},
    }


def install_mac(remove: bool) -> None:
    target = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True, check=False)
    if remove:
        target.unlink(missing_ok=True)
        return
    target.write_bytes(plistlib.dumps(mac_plist(Path(sys.executable).resolve())))
    subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=True)


def windows_command(python: Path) -> str:
    def quote(text: object) -> str:
        return "'" + str(text).replace("'", "''") + "'"

    triggers = ", ".join(f"(New-ScheduledTaskTrigger -Daily -At {hour}:00)" for hour in HOURS)
    argument = quote(f'"{SCRIPT}"')
    return (f"$action = New-ScheduledTaskAction -Execute {quote(python)} -Argument {argument}; "
            f"$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable; "
            f"Register-ScheduledTask -Force -TaskName '{LABEL}' -Action $action -Trigger @({triggers}) -Settings $settings")


def install_windows(remove: bool) -> None:
    python = Path(sys.executable).resolve()
    windowless = python.with_name("pythonw.exe")
    command = f"Unregister-ScheduledTask -TaskName '{LABEL}' -Confirm:$false" if remove else windows_command(windowless if windowless.exists() else python)
    subprocess.run(["powershell", "-NoProfile", "-Command", command], check=True)


def main() -> None:
    remove = "--remove" in sys.argv
    if sys.platform == "darwin":
        install_mac(remove)
    elif sys.platform == "win32":
        install_windows(remove)
    else:
        print(f"Add this to your crontab:\n0 {','.join(map(str, HOURS))} * * * {Path(sys.executable).resolve()} {SCRIPT}")
        return
    print("Schedule removed" if remove else "Jobs will be fetched at 9am and 9pm")


if __name__ == "__main__":
    main()
