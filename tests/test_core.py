"""Tests for the pure, side-effect-free parts of shadowzip."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadow_zip.core import ShadowSnapshot, build_manifest, sha256_file


def test_sha256_file(tmp_path: Path) -> None:
    f = tmp_path / "data.bin"
    f.write_bytes(b"hello world")
    assert sha256_file(f) == "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"


def test_build_manifest(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "sub" / "b.txt").write_text("bb")
    (tmp_path / "swapfile").write_text("x")  # excluded
    (tmp_path / "link").symlink_to(tmp_path / "a.txt")  # symlinks skipped

    out = tmp_path / "manifest.json"
    count = build_manifest(tmp_path, out)
    assert count == 2

    data = json.loads(out.read_text())
    paths = [e["path"] for e in data["files"]]
    assert sorted(paths) == ["a.txt", "sub/b.txt"]
    for entry in data["files"]:
        assert len(entry["sha256"]) == 64
        assert entry["size"] > 0


@pytest.mark.parametrize(
    "backend, source",
    [
        ("lvm", "vg0/root"),
        ("btrfs", "/mnt/btrfs-root"),
        ("zfs", "tank/root"),
    ],
)
def test_snapshot_dry_run_prints_commands_and_cleans_up(
    backend: str, source: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Dry run must not touch the system: it only prints the command list.
    with ShadowSnapshot(backend, source, "shadowzip_test", None, dry_run=True) as snap_root:
        pass
    out = capsys.readouterr().out
    assert "+ lvcreate" in out if backend == "lvm" else True
    assert "+ btrfs subvolume snapshot" in out if backend == "btrfs" else True
    assert "+ zfs snapshot tank/root@shadowzip_test" in out
    assert "+ umount" in out
    assert "lvremove" in out if backend == "lvm" else True
    assert "btrfs subvolume delete" in out if backend == "btrfs" else True
    assert "+ zfs destroy tank/root@shadowzip_test" in out
    assert snap_root is not None


def test_lvm_source_validation() -> None:
    with pytest.raises(ValueError, match="vg/lv"):
        with ShadowSnapshot("lvm", "noslash", "s", None, dry_run=True):
            pass
