"""Command line interface for shadowzip."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

from .core import EXCLUDES, ShadowSnapshot, build_manifest, run, sha256_file


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="shadowzip", description="Create a read-only shadow snapshot and compress it.")
    p.add_argument("--backend", choices=["lvm", "btrfs", "zfs", "part"], required=True)
    p.add_argument(
        "--source",
        required=True,
        help="LVM: vg/lv | Btrfs: mounted subvolume path | ZFS: pool/dataset | Partition: /dev/sdXN device",
    )
    p.add_argument("--output", required=True, help="Output archive path (.7z or .zip)")
    p.add_argument("--format", choices=["7z", "zip"], default="7z")
    p.add_argument("--level", type=int, choices=range(1, 10), default=5, help="Compression level 1-9")
    p.add_argument("--lvm-size", help="Reserve size for thick LVM snapshots, e.g. 5G (omit for thin pools)")
    p.add_argument("--execute", action="store_true", help="Run commands instead of printing a dry run")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dry_run = not args.execute
    out_path = Path(args.output).resolve()

    if not dry_run and os.geteuid() != 0:
        print("Error: run as root (sudo) when --execute is set.", file=sys.stderr)
        return 2
    if not dry_run and shutil.which("7z") is None:
        print("Error: 7z binary not found (install p7zip-full or 7zip).", file=sys.stderr)
        return 2

    snap_name = f"shadowzip_{int(time.time())}"
    try:
        with ShadowSnapshot(args.backend, args.source, snap_name, args.lvm_size, dry_run) as snap_root:
            manifest_path = out_path.with_suffix(out_path.suffix + ".manifest.json")
            if not dry_run:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                count = build_manifest(snap_root, manifest_path)
                print(f"Hashed {count} files -> {manifest_path}")

            cmd = ["7z", "a", f"-t{args.format}", f"-mx={args.level}", "-mmt=on"]
            if args.format == "7z":
                cmd.extend(["-m0=lzma2", "-snl"])
            else:
                cmd.append("-snl")
            for pat in EXCLUDES:
                cmd.append(f"-xr!{pat}")
            cmd.extend([str(out_path), f"{snap_root}/."])
            run(cmd, dry_run=dry_run)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2

    run(["7z", "t", str(out_path)], dry_run=dry_run)

    if not dry_run:
        digest = sha256_file(out_path)
        receipt = out_path.with_suffix(out_path.suffix + ".sha256")
        receipt.write_text(f"{digest}  {out_path.name}\n", encoding="utf-8")
        print(f"Verified archive receipt -> {receipt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
