"""Build the Linux installer after deploy/build-web.sh. No git metadata needed."""
import argparse
import hashlib
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0"


def build(output, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+(-rc\.\d+)?", version):
        raise ValueError("Expected a release version such as 0.1.0")
    files = {
        "__main__.py": ROOT / "release/install.py",
        "mars": ROOT / "release/mars.py",
    }
    # Allowlist runtime files only. Never archive a checkout or a home directory.
    for pattern in ("ledger/*.py", "connectors/*.py", "connectors/*.ts",
                    "web/index.html", "web/style.css", "web/app.js",
                    "portal/dist-local/local.html", "portal/dist-local/assets/*.js",
                    "portal/dist-local/assets/*.css"):
        paths = sorted(ROOT.glob(pattern))
        if not paths:
            raise ValueError(f"Missing {pattern}. Run bash deploy/build-web.sh first.")
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Unexpected file: {path}")
            files[path.relative_to(ROOT).as_posix()] = path
    for package in ("react", "react-dom", "scheduler", "lucide-react"):
        files[f"licenses/{package}.txt"] = ROOT / "portal/node_modules" / package / "LICENSE"
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"mars-{version}-linux.pyz"
    with ZipFile(target, "w") as bundle:
        bundle.writestr(ZipInfo("VERSION"), version + "\n")
        for name, path in sorted(files.items()):
            content = path.read_bytes()
            if name in ("web/index.html", "portal/dist-local/local.html"):
                content = content.replace(b"<head>", b'<head><meta name="mars-install" content="linux">', 1)
            bundle.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    line = f"{checksum}  {target.name}\n"
    target.with_suffix(".pyz.sha256").write_text(line)
    print(line, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", default=VERSION)
    args = parser.parse_args()
    build(args.output, args.version)
