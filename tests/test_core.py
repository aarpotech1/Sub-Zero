"""Tests for the pure, side-effect-free parts of shadowzip.

Written in plain unittest style so the suite runs with no third-party
test dependencies (no pytest required).
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from shadow_zip.core import ShadowSnapshot, build_manifest, sha256_file


class ShadowZipCoreTests(unittest.TestCase):
    def _tmp(self) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def test_sha256_file(self) -> None:
        f = self._tmp() / "data.bin"
        f.write_bytes(b"hello world")
        self.assertEqual(
            sha256_file(f),
            "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9",
        )

    def test_build_manifest(self) -> None:
        tmp_path = self._tmp()
        (tmp_path / "sub").mkdir()
        (tmp_path / "a.txt").write_text("a")
        (tmp_path / "sub" / "b.txt").write_text("bb")
        (tmp_path / "swapfile").write_text("x")  # excluded
        (tmp_path / "link").symlink_to(tmp_path / "a.txt")  # symlinks skipped

        out = tmp_path / "manifest.json"
        count = build_manifest(tmp_path, out)
        self.assertEqual(count, 2)

        data = json.loads(out.read_text())
        paths = [e["path"] for e in data["files"]]
        self.assertEqual(sorted(paths), ["a.txt", "sub/b.txt"])
        for entry in data["files"]:
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertGreater(entry["size"], 0)

    def test_snapshot_dry_run_prints_commands_and_cleans_up(self) -> None:
        # Dry run must not touch the system: it only prints the command list.
        # Each backend is checked for its own commands only.
        cases = [
            ("lvm", "vg0/root", ["+ lvcreate", "lvremove", "+ umount"]),
            # btrfs snapshots live in place as subvolumes: nothing is mounted,
            # so there is no umount step for this backend.
            ("btrfs", "/mnt/btrfs-root", ["+ btrfs subvolume snapshot", "btrfs subvolume delete"]),
            ("zfs", "tank/root", ["+ zfs snapshot tank/root@shadowzip_test", "+ zfs destroy tank/root@shadowzip_test", "+ umount"]),
            # A plain partition is mounted read-only as it stands; no
            # snapshot is created and nothing is destroyed afterwards.
            ("part", "/dev/sdz9", ["+ mount -o ro /dev/sdz9", "+ umount"]),
        ]
        for backend, source, needles in cases:
            with self.subTest(backend=backend):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    with ShadowSnapshot(backend, source, "shadowzip_test", None, dry_run=True) as snap_root:
                        pass
                out = buf.getvalue()
                for needle in needles:
                    self.assertIn(needle, out)
                self.assertIsNotNone(snap_root)

    def test_lvm_source_validation(self) -> None:
        with self.assertRaises(ValueError) as cm:
            with ShadowSnapshot("lvm", "noslash", "s", None, dry_run=True):
                pass
        self.assertIn("vg/lv", str(cm.exception))

    def test_partition_source_validation(self) -> None:
        with self.assertRaises(ValueError) as cm:
            with ShadowSnapshot("part", "sdz9", "s", None, dry_run=True):
                pass
        self.assertIn("/dev/", str(cm.exception))

    def test_volumes_and_disk_capture_dry_run(self) -> None:
        from shadow_zip import cli as sz_cli

        buf = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            code = sz_cli.main(
                [
                    "--backend", "part", "--source", "/dev/sdz9",
                    "--output", "/tmp/shadowzip-test.7z",
                    "--volumes", "100m", "--disk", "/dev/sdz",
                ]
            )
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("-v100m", out)
        self.assertIn("sfdisk", out)
        self.assertIn("--dump", out)
        self.assertIn("dd", out)
        self.assertIn("if=/dev/sdz", out)
        self.assertIn("/tmp/shadowzip-test.7z.001", out)

    def test_volume_size_validation(self) -> None:
        from shadow_zip import cli as sz_cli

        err = io.StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit):
                sz_cli.parse_args(
                    [
                        "--backend", "part", "--source", "/dev/sdz9",
                        "--output", "/tmp/s.7z", "--volumes", "abc",
                    ]
                )

    def test_partition_maker_sizes(self) -> None:
        from shadow_zip.partition import parse_size_mib

        self.assertEqual(parse_size_mib("512M"), 512)
        self.assertEqual(parse_size_mib("50G"), 51200)
        self.assertEqual(parse_size_mib("2T"), 2097152)
        with self.assertRaises(ValueError):
            parse_size_mib("50")
        with self.assertRaises(ValueError):
            parse_size_mib("abc")

    def test_partition_maker_plan(self) -> None:
        from shadow_zip.partition import build_plan

        device, commands = build_plan("/dev/sdz", 51200, fs="ext4", label="DATA")
        self.assertEqual(device, "/dev/sdz1")
        flat = [" ".join(c) for c in commands]
        self.assertTrue(any("mkpart" in c and "51201MiB" in c for c in flat))
        self.assertTrue(
            any(c.startswith("mkfs.ext4") and "-L DATA" in c and c.endswith("/dev/sdz1") for c in flat)
        )

    def test_partition_maker_cli_dry_run(self) -> None:
        from shadow_zip import cli as sz_cli

        buf = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            code = sz_cli.main(["--make-partition", "--disk", "/dev/sdz", "--size", "50G"])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("parted", out)
        self.assertIn("mkfs.ext4", out)

    def test_partition_maker_needs_disk_and_size(self) -> None:
        from shadow_zip import cli as sz_cli

        err = io.StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit):
                sz_cli.main(["--make-partition", "--size", "50G"])


if __name__ == "__main__":
    unittest.main()
