"""Disposable Moodle site for MoodleBridge's integration tests.

Usage::

    python integration/lab.py up PATH_TO_MOODLE_CHECKOUT  # writes .integration/lab.json
    MOODLEBRIDGE_IT_LAB=.integration/lab.json pytest -m integration
    python integration/lab.py down  # removes the containers and volumes

The Moodle source is streamed into a Docker volume with ``git archive`` rather
than bind-mounted, which keeps it fast on every platform and leaves the
checkout untouched. Everything the lab creates is synthetic.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE = ROOT / ".integration"
COMPOSE = ["docker", "compose", "-f", str(HERE / "compose.yaml")]
SOURCE_VOLUME = "moodlebridge-it-source"
WWWROOT = "https://localhost:8443"
MOODLE_IMAGE = (
    "docker.io/moodlehq/moodle-php-apache"
    "@sha256:04a57da386509096b0c686215e472395773f641ca14b89633420d83c3ffe29fc"
)


def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    shown = [re.sub(r"(pass(?:word)?=).*", r"***", a, flags=re.IGNORECASE) for a in args]
    print("+", " ".join(shown), file=sys.stderr, flush=True)
    return subprocess.run(args, check=True, **kwargs)  # type: ignore[call-overload,no-any-return]


def compose(*args: str, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    return run([*COMPOSE, *args], **kwargs)


def load_source(checkout: Path) -> None:
    """Replace the source volume's content with ``checkout`` at HEAD plus config.php."""
    run(["docker", "volume", "create", SOURCE_VOLUME], stdout=subprocess.DEVNULL)
    unpack = ["docker", "run", "--rm", "-i", "-v", f"{SOURCE_VOLUME}:/src", MOODLE_IMAGE]
    run([*unpack, "sh", "-c", "find /src -mindepth 1 -delete"])
    archive = subprocess.Popen(
        ["git", "-C", str(checkout), "archive", "--format=tar", "HEAD"],
        stdout=subprocess.PIPE,
    )
    run([*unpack, "tar", "-x", "-C", "/src"], stdin=archive.stdout)
    if archive.wait() != 0:
        raise SystemExit("git archive failed")
    with (HERE / "config.php").open("rb") as config:
        run([*unpack, "sh", "-c", "cat > /src/config.php"], stdin=config)


def php(script: str, *args: str, stdin: bytes | None = None) -> bytes:
    result = compose(
        "exec",
        "-T",
        "-u",
        "www-data",
        "moodle",
        "php",
        script,
        *args,
        input=stdin,
        stdout=subprocess.PIPE,
    )
    return result.stdout


def wait_for_ca(path: Path) -> None:
    for _ in range(60):
        done = subprocess.run(
            [*COMPOSE, "cp", "proxy:/data/caddy/pki/authorities/local/root.crt", str(path)],
            capture_output=True,
            check=False,
        )
        if done.returncode == 0:
            return
        time.sleep(1)
    raise SystemExit("the proxy did not create its certificate authority")


def up(checkout: Path) -> None:
    if not (checkout / "lib" / "setup.php").is_file():
        raise SystemExit(f"{checkout} is not a Moodle checkout")
    compose("down", "--volumes", "--remove-orphans")
    load_source(checkout)
    compose("up", "--detach", "--wait")
    compose("exec", "-T", "moodle", "chown", "-R", "www-data:www-data", "/var/www/moodledata")
    admin_password = "Admin-" + secrets.token_urlsafe(12)
    student_password = "Student-" + secrets.token_urlsafe(12)
    php(
        "admin/cli/install_database.php",
        "--agree-license",
        "--lang=en",
        f"--adminpass={admin_password}",
        "--adminemail=admin@example.invalid",
        "--fullname=MoodleBridge Lab",
        "--shortname=lab",
    )
    seed = (HERE / "seed.php").read_bytes()
    compose("exec", "-T", "moodle", "sh", "-c", "cat > /tmp/seed.php", input=seed)
    output = compose(
        "exec",
        "-T",
        "-u",
        "www-data",
        "-e",
        f"LAB_STUDENT_PASSWORD={student_password}",
        "moodle",
        "php",
        "/tmp/seed.php",
        stdout=subprocess.PIPE,
    ).stdout
    lab = json.loads(output)
    STATE.mkdir(exist_ok=True)
    ca = STATE / "ca.pem"
    wait_for_ca(ca)
    lab.update(url=WWWROOT, ca_file=str(ca), password=student_password)
    (STATE / "lab.json").write_text(json.dumps(lab, indent=2), encoding="utf-8")
    print(f"Moodle {lab['release']} is ready at {WWWROOT}; details in {STATE / 'lab.json'}")


def teacher_roster_probe() -> None:
    """Run only against the existing disposable lab; never register a service."""
    if not (STATE / "lab.json").is_file():
        raise SystemExit("Create a disposable integration lab first.")
    script = (HERE / "teacher_roster_probe.php").read_bytes()
    target = "/tmp/moodlebridge-teacher-roster-probe.php"
    compose("exec", "-T", "moodle", "sh", "-c", f"cat > {target}", input=script)
    helper = (HERE / "local_mbteacherlab" / "locallib.php").read_bytes()
    compose(
        "exec",
        "-T",
        "moodle",
        "sh",
        "-c",
        "cat > /tmp/mbteacherlab-roster-contract.php",
        input=helper,
    )
    print(php(target, "--synthetic-lab").decode().strip())


def teacher_rest_probe() -> None:
    """Install and qualify the test-only service in the already-seeded lab."""
    if not (STATE / "lab.json").is_file() or not (STATE / "ca.pem").is_file():
        raise SystemExit("Create a disposable integration lab first.")
    target = "/tmp/mbteacherlab-rest-probe.php"
    script = (HERE / "teacher_rest_probe.php").read_bytes()
    compose("exec", "-T", "moodle", "sh", "-c", f"cat > {target}", input=script)
    php("-l", target)
    root = php(target, "--check-site").decode().strip()
    if root not in ("/var/www/html", "/var/www/html/public"):
        raise SystemExit("Unexpected synthetic lab directory.")
    compose("cp", str(HERE / "local_mbteacherlab"), f"moodle:{root}/local/mbteacherlab")
    compose("cp", str(STATE / "ca.pem"), "moodle:/tmp/mbteacherlab-ca.pem")
    # The copied public CA may retain the source file's restrictive mode.
    # Only this certificate (not the CA private key) needs to be readable.
    compose("exec", "-T", "moodle", "chmod", "0644", "/tmp/mbteacherlab-ca.pem")
    compose("exec", "-T", "-u", "www-data", "moodle", "test", "-r", "/tmp/mbteacherlab-ca.pem")
    for path in sorted((HERE / "local_mbteacherlab").rglob("*.php")):
        relative = path.relative_to(HERE / "local_mbteacherlab").as_posix()
        php("-l", f"{root}/local/mbteacherlab/{relative}")
    php("/var/www/html/admin/cli/upgrade.php", "--non-interactive")
    print(php(target, "--synthetic-lab").decode().strip())


def down() -> None:
    compose("down", "--volumes", "--remove-orphans")
    subprocess.run(["docker", "volume", "rm", "--force", SOURCE_VOLUME], check=False)
    for name in ("lab.json", "ca.pem"):
        (STATE / name).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("up", help="install and seed a fresh Moodle site")
    start.add_argument("checkout", type=Path, help="a git checkout of Moodle (4.5 or later)")
    commands.add_parser("teacher-roster-probe", help="test a synthetic teacher aggregate contract")
    commands.add_parser("teacher-rest-probe", help="qualify the synthetic-only REST service")
    commands.add_parser("down", help="remove the lab's containers and volumes")
    args = parser.parse_args()
    if args.command == "up":
        up(args.checkout.resolve())
    elif args.command == "teacher-roster-probe":
        teacher_roster_probe()
    elif args.command == "teacher-rest-probe":
        teacher_rest_probe()
    else:
        down()


if __name__ == "__main__":
    main()
