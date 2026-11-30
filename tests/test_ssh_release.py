import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts.prepare_ssh_release import checked_file, license_texts, prepare


class ReleaseTests(unittest.TestCase):
    def test_bad_hash_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "public.ipk").write_bytes(b"wrong")
            item = {"filename": "public.ipk", "sha256": "0" * 64}
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                checked_file(root, item)
            (root / "link.ipk").symlink_to(root / "public.ipk")
            with self.assertRaisesRegex(ValueError, "regular"):
                checked_file(root, {**item, "filename": "link.ipk"})
            with self.assertRaisesRegex(ValueError, "basenames"):
                checked_file(root, {**item, "filename": "../public.ipk"})

    def test_missing_license_fails(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz"):
            pass
        with self.assertRaisesRegex(ValueError, "Missing third-party license"):
            license_texts(buffer.getvalue(), ["source/LICENSE"])

    def test_release_uses_only_allowlist_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache, source_cache, output = root / "cache", root / "sources", root / "release"
            cache.mkdir()
            source_cache.mkdir()
            (root / "third_party/ssh").mkdir(parents=True)
            package = b"public package"
            (cache / "public.ipk").write_bytes(package)
            # A cache scan would accidentally include this file.
            (cache / "private.key").write_bytes(b"must never be published")
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                member = tarfile.TarInfo("source/LICENSE")
                member.size = len(b"public license")
                archive.addfile(member, io.BytesIO(b"public license"))
            source = buffer.getvalue()
            (source_cache / "source.tar.gz").write_bytes(source)
            lock = {"packages": [{"filename": "public.ipk", "sha256": hashlib.sha256(package).hexdigest()}]}
            sources = {"sources": [{"filename": "source.tar.gz", "sha256": hashlib.sha256(source).hexdigest(),
                                    "license_files": ["source/LICENSE"]}]}
            (root / "entware.lock.json").write_text(json.dumps(lock))
            (root / "third_party/ssh/sources.lock.json").write_text(json.dumps(sources))
            (root / "third_party/ssh/README.md").write_text("public source notes")
            (root / "NOTICE.md").write_text("public notice")
            with patch("scripts.prepare_ssh_release.ROOT", root), \
                    patch("scripts.prepare_ssh_release.build") as build:
                prepare(cache, source_cache, output)
                build.assert_called_once()
                with self.assertRaisesRegex(ValueError, "already exists"):
                    prepare(cache, source_cache, output)
            self.assertEqual({p.name for p in output.iterdir()}, {
                "public.ipk", "source.tar.gz", "THIRD-PARTY-LICENSES.txt", "entware.lock.json",
                "sources.lock.json", "SOURCE-README.md", "NOTICE.md", "MANIFEST.json", "SHA256SUMS"})
            self.assertIn(b"public license", (output / "THIRD-PARTY-LICENSES.txt").read_bytes())
            for line in (output / "SHA256SUMS").read_text().splitlines():
                digest, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest)
