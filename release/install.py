"""Install MARS for the current Linux user. Leaves data and client settings alone."""
import argparse
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def install():
    if not sys.platform.startswith("linux") or sys.version_info < (3, 10):
        sys.exit("MARS requires Linux and Python 3.10+")
    try:
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(body, tokenize='trigram')")
    except sqlite3.Error:
        sys.exit("Use Python with SQLite FTS5 and trigram support")
    home = Path.home()
    root = home / ".local/opt/mars"
    command = home / ".local/bin/mars"
    if command.is_symlink():
        previous = command.readlink()
        if (previous.parent.parent != root or previous.name != "mars"
                or not (previous.parent / "VERSION").is_file()):
            sys.exit(f"Existing link is not a MARS installation: {command}")
    elif command.exists():
        sys.exit(f"Refusing to replace {command}")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    command.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(sys.argv[0]) as bundle, TemporaryDirectory(dir=root) as tmp:
        version = bundle.read("VERSION").decode().strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+(-rc\.\d+)?", version):
            sys.exit("Invalid MARS version")
        target = root / version
        if target.is_symlink():
            sys.exit(f"Unexpected link: {target}")
        staging = Path(tmp) / "stage"
        for name in bundle.namelist():
            if name == "__main__.py":
                continue
            if Path(name).is_absolute() or ".." in Path(name).parts:
                sys.exit("Invalid package path")
            bundle.extract(name, staging)
        (staging / "mars").chmod(0o755)
        if target.exists():
            # A version is immutable, including when a release is installed twice.
            for path in staging.rglob("*"):
                if path.is_file():
                    old = target / path.relative_to(staging)
                    if not old.is_file() or old.is_symlink() or old.read_bytes() != path.read_bytes():
                        sys.exit(f"Conflicting installation: {old}")
        else:
            staging.rename(target)
    with TemporaryDirectory(dir=command.parent) as tmp:
        link = Path(tmp) / "mars"
        link.symlink_to(target / "mars")
        link.replace(command)
    print(f"MARS {version} installed. Start with \"{command}\" serve", flush=True)
    print(f'连接 MARS 云端（可选）· "{command}" connect Pi "MARS 服务地址或团队邀请链接"（也可将 Pi 换成 Codex，无浏览器加 --manual）', flush=True)
    return command


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", action="store_true", help="Start the loopback Web server in the foreground")
    args = parser.parse_args()
    executable = install()
    if args.start:
        os.execl(executable, str(executable), "serve")
