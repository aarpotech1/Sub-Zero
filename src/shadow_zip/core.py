"""Snapshot and manifest machinery for shadowzip."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXCLUDES = [
    "proc/*",
    "sys/*",
    "dev/*",
    "run/*",
    "tmp/*",
    "mnt/*",
    "media/*",
    "lost+found",
    "swapfile",
    "swap.img",
]


def run(cmd: list[str], *, check: bool = True, dry_run: bool = False) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd))
    if dry_run:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    proc = subprocess.run(cmd, text=True, capture_output=True)
    if check and proc.returncode != 0:
        if proc.stderr:
            print(proc.stderr.strip(), file=sys.stderr)
        raise subprocess.CalledProcessError(proc.returncode, cmd)
    return proc


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(root: Path, manifest_path: Path) -> int:
    entries: list[dict[str, object]] = []
    skip_tops = {"proc", "sys", "dev", "run", "tmp", "mnt", "media", "lost+found"}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root)
        if rel_dir == Path("."):
            dirnames[:] = sorted(d for d in dirnames if d not in skip_tops)
        else:
            dirnames.sort()
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = str(full.relative_to(root))
            if rel in {"swapfile", "swap.img"}:
                continue
            try:
                st = full.lstat()
            except OSError:
                continue
            if not full.is_file() or full.is_symlink():
                continue
            entries.append(
                {
                    "path": rel,
                    "size": st.st_size,
                    "sha256": sha256_file(full),
                }
            )
    manifest_path.write_text(json.dumps({"files": entries}, indent=2) + "\n", encoding="utf-8")
    return len(entries)


class ShadowSnapshot:
    def __init__(
        self,
        backend: str,
        source: str,
        snap_name: str,
        lvm_size: str | None,
        dry_run: bool,
    ) -> None:
        self.backend = backend
        self.source = source
        self.snap_name = snap_name
        self.lvm_size = lvm_size
        self.dry_run = dry_run
        self.mount_dir: Path | None = None
        self.created_ref: str | None = None
        self.mounted = False

    def __enter__(self) -> Path:
        self.mount_dir = Path(tempfile.mkdtemp(prefix="shadow_zip_"))
        if self.backend == "lvm":
            if "/" not in self.source:
                raise ValueError(f"LVM --source must be vg/lv, got: {self.source}")
            vg, lv = self.source.split("/", 1)
            cmd = ["lvcreate", "-s", "-n", self.snap_name]
            if self.lvm_size:
                cmd.extend(["-L", self.lvm_size])
            else:
                cmd.extend(["--setactivationskip", "n"])
            cmd.append(f"{vg}/{lv}")
            run(cmd, dry_run=self.dry_run)
            self.created_ref = f"/dev/{vg}/{self.snap_name}"
            # Try a plain read-only mount first; retry with nouuid for xfs-based LVs.
            proc = run(["mount", "-o", "ro", self.created_ref, str(self.mount_dir)], check=False, dry_run=self.dry_run)
            if proc.returncode != 0 and not self.dry_run:
                run(["mount", "-o", "ro,nouuid", self.created_ref, str(self.mount_dir)])
            self.mounted = True
            return self.mount_dir

        if self.backend == "btrfs":
            # A btrfs snapshot must live on the same filesystem as its source,
            # so put it inside the source (not in /tmp).
            snap_dir = Path(self.source) / self.snap_name
            run(["btrfs", "subvolume", "snapshot", "-r", self.source, str(snap_dir)], dry_run=self.dry_run)
            self.created_ref = str(snap_dir)
            return snap_dir

        if self.backend == "zfs":
            ref = f"{self.source}@{self.snap_name}"
            run(["zfs", "snapshot", ref], dry_run=self.dry_run)
            self.created_ref = ref
            run(["mount", "-t", "zfs", "-o", "ro", ref, str(self.mount_dir)], dry_run=self.dry_run)
            self.mounted = True
            return self.mount_dir

        if self.backend == "part":
            # A plain partition has no snapshot mechanism of its own, so
            # there is nothing to create: mount the device read-only as it
            # stands and pack that. Nothing is written to the device. The
            # partition must be unmounted (or already mounted read-only);
            # if it is in use read-write, the mount fails and nothing runs.
            if not self.source.startswith("/dev/"):
                raise ValueError(f"partition --source must be a /dev/ device, got: {self.source}")
            run(["mount", "-o", "ro", self.source, str(self.mount_dir)], dry_run=self.dry_run)
            self.mounted = True
            return self.mount_dir

        raise ValueError(f"Unsupported backend: {self.backend}")

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.mounted and self.mount_dir is not None:
            run(["umount", str(self.mount_dir)], check=False, dry_run=self.dry_run)
        if self.created_ref is not None:
            if self.backend == "lvm":
                run(["lvremove", "-f", self.created_ref], check=False, dry_run=self.dry_run)
            elif self.backend == "btrfs":
                run(["btrfs", "subvolume", "delete", self.created_ref], check=False, dry_run=self.dry_run)
            elif self.backend == "zfs":
                run(["zfs", "destroy", self.created_ref], check=False, dry_run=self.dry_run)
        if self.mount_dir is not None and not self.dry_run:
            shutil.rmtree(self.mount_dir, ignore_errors=True)
