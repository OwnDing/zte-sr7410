#!/usr/bin/env python3
"""Stage only pinned public packages, corresponding sources and notices."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sr7410.runtime import ROOT, build


def checked_file(directory: Path, item: dict) -> bytes:
    name = item["filename"]
    if Path(name).name != name or name in (".", ".."):
        raise ValueError("Release filenames must be plain basenames")
    path = directory / name
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing regular source/package file: {name}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise ValueError(f"SHA256 mismatch: {name}")
    if "bytes" in item and len(data) != item["bytes"]:
        raise ValueError(f"Size mismatch: {name}")
    return data


def license_texts(data: bytes, paths: list[str]) -> bytes:
    found = {}
    # Read named text members only; never unpack third-party sources to disk.
    with tarfile.open(fileobj=io.BytesIO(data), mode="r|*") as archive:
        for member in archive:
            if member.name in paths:
                if not member.isfile() or member.size > 1024 * 1024:
                    raise ValueError("Unexpected license archive member")
                found[member.name] = archive.extractfile(member).read()
                if len(found) == len(paths):
                    break
    if set(found) != set(paths):
        raise ValueError("Missing third-party license text")
    return b"\n\n".join(b"===== " + name.encode() + b" =====\n" + found[name]
                         for name in paths)


def prepare(cache: Path, source_cache: Path, output: Path) -> Path:
    if output.exists() or output.is_symlink():
        raise ValueError("Release output directory already exists")
    lock = json.loads((ROOT / "entware.lock.json").read_text())
    sources = json.loads((ROOT / "third_party/ssh/sources.lock.json").read_text())
    files = {item["filename"]: checked_file(cache, item) for item in lock["packages"]}
    notices = []
    for item in sources["sources"]:
        data = checked_file(source_cache, item)
        if item["filename"] in files:
            raise ValueError("Duplicate release filename")
        files[item["filename"]] = data
        notices.append(license_texts(data, item["license_files"]))
    # Also enforce the tested ELF hashes, relocation counts and complete runtime.
    with tempfile.TemporaryDirectory(prefix="sr7410-release-check-") as directory:
        build(Path(directory) / "runtime.tar.gz", cache)
    files["THIRD-PARTY-LICENSES.txt"] = b"\n\n".join(notices) + b"\n"
    files["entware.lock.json"] = (ROOT / "entware.lock.json").read_bytes()
    files["sources.lock.json"] = (ROOT / "third_party/ssh/sources.lock.json").read_bytes()
    files["SOURCE-README.md"] = (ROOT / "third_party/ssh/README.md").read_bytes()
    files["NOTICE.md"] = (ROOT / "NOTICE.md").read_bytes()
    manifest = {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for name, data in sorted(files.items())}
    files["MANIFEST.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        for name, data in sorted(files.items())).encode()
    # No directory scans or router backups: only the explicit public allowlist.
    output.mkdir(parents=True)
    for name, data in files.items():
        with (output / name).open("xb") as destination:
            destination.write(data)
    return output


def main():
    parser = argparse.ArgumentParser(description="准备固定 SSH 依赖及对应源码的 Release 附件")
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/entware"))
    parser.add_argument("--source-cache-dir", type=Path, default=Path(".cache/ssh-sources"))
    parser.add_argument("--output", type=Path, default=Path("build/ssh-deps-v1"))
    args = parser.parse_args()
    try:
        result = prepare(args.cache_dir, args.source_cache_dir, args.output)
    except (OSError, ValueError, tarfile.TarError) as exc:
        parser.exit(1, f"发布准备停止：{exc}\n")
    print(f"已准备：{result}；仅包含锁定公开依赖、源码和许可证。")


if __name__ == "__main__":
    main()
