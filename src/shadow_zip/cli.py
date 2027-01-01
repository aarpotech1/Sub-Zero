"""Command line interface for shadowzip."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from pathlib import Path

from .core import EXCLUDES, ShadowSnapshot, build_manifest, run, sha256_file
from .partition import build_plan, disk_in_use, parse_size_mib


def _volume_size(value: str) -> str:
    if not re.fullmatch(r"\d+[bkmg]", value.lower()):
        raise argparse.ArgumentTypeError(
            f"volume size must be a number plus b, k, m or g, got: {value}"
        )
    return value.lower()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="subzero", description="Sub-Zero by AArpotech1: create a read-only shadow snapshot and compress it.")
    p.add_argument("--backend", choices=["lvm", "btrfs", "zfs", "part"], help="Snapshot backend (snapshot mode)")
    p.add_argument(
        "--source",
        help="LVM: vg/lv | Btrfs: mounted subvolume path | ZFS: pool/dataset | Partition: /dev/sdXN device",
    )
    p.add_argument("--output", help="Output archive path (.7z or .zip)")
    p.add_argument("--format", choices=["7z", "zip"], default="7z")
    p.add_argument("--level", type=int, choices=range(1, 10), default=5, help="Compression level 1-9")
    p.add_argument("--lvm-size", help="Reserve size for thick LVM snapshots, e.g. 5G (omit for thin pools)")
    p.add_argument("--volumes", type=_volume_size, metavar="SIZE", help="Split the archive into volumes of SIZE each, e.g. 100m or 4g")
    p.add_argument("--disk", metavar="DEVICE", help="Snapshot mode: also capture this whole disk's partition table (sfdisk) and boot sector beside the archive | Partition maker: the disk to partition, e.g. /dev/sdz")
    p.add_argument("--make-partition", action="store_true", help="Partition maker mode: carve a new partition of --size on --disk instead of taking a snapshot")
    p.add_argument("--size", metavar="SIZE", help="Partition maker: size of the new partition, e.g. 512M, 50G, 2T")
    p.add_argument("--fs", choices=["ext4", "xfs", "btrfs", "fat32", "none"], default="ext4", help="Partition maker: filesystem to lay down (default ext4; none formats nothing)")
    p.add_argument("--label", help="Partition maker: filesystem label for the new partition")
    p.add_argument("--start", metavar="SIZE", help="Partition maker: start position on the disk, e.g. 1M (default) or 100G")
    p.add_argument("--new-table", action="store_true", help="Partition maker: write a fresh GPT partition table first (ERASES the disk's existing table)")
    p.add_argument("--execute", action="store_true", help="Run commands instead of printing a dry run")
    args = p.parse_args(argv)
    if args.make_partition:
        if not args.disk or not args.size:
            p.error("--make-partition needs --disk DEVICE and --size SIZE")
    else:
        missing = ["--" + name for name in ("backend", "source", "output") if getattr(args, name) is None]
        if missing:
            p.error("snapshot mode needs: " + ", ".join(missing))
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dry_run = not args.execute

    if args.make_partition:
        if not args.disk.startswith("/dev/"):
            print("Error: --disk must be a /dev/ device.", file=sys.stderr)
            return 2
        try:
            size_mib = parse_size_mib(args.size)
            start_mib = parse_size_mib(args.start) if args.start else 1
            device, commands = build_plan(
                args.disk,
                size_mib,
                fs=args.fs,
                label=args.label,
                start_mib=start_mib,
                new_table=args.new_table,
            )
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 2
        print(
            f"Partition maker: new {args.fs} partition {device} on {args.disk}"
            f" — {size_mib} MiB starting at {start_mib} MiB"
        )
        if not dry_run:
            if os.geteuid() != 0:
                print("Error: run as root (sudo) when --execute is set.", file=sys.stderr)
                return 2
            if disk_in_use(args.disk):
                print(
                    f"Error: {args.disk} or one of its partitions is mounted;"
                    " refusing to change its partition table.",
                    file=sys.stderr,
                )
                return 2
            for tool in ("parted", "partprobe"):
                if shutil.which(tool) is None:
                    print(f"Error: {tool} binary not found (install parted).", file=sys.stderr)
                    return 2
        for cmd in commands:
            run(cmd, dry_run=dry_run)
        return 0

    out_path = Path(args.output).resolve()

    if not dry_run and os.geteuid() != 0:
        print("Error: run as root (sudo) when --execute is set.", file=sys.stderr)
        return 2
    if not dry_run and shutil.which("7z") is None:
        print("Error: 7z binary not found (install p7zip-full or 7zip).", file=sys.stderr)
        return 2
    if args.disk and not dry_run and shutil.which("sfdisk") is None:
        print("Error: sfdisk binary not found (install util-linux) for --disk capture.", file=sys.stderr)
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
            if args.volumes:
                cmd.append(f"-v{args.volumes}")
            for pat in EXCLUDES:
                cmd.append(f"-xr!{pat}")
            cmd.extend([str(out_path), f"{snap_root}/."])
            run(cmd, dry_run=dry_run)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2

    layout_files: list[Path] = []
    if args.disk:
        # The drive's layout papers, saved beside the archive so a restore
        # can rebuild the disk's structure and boot, not just its files.
        sfdisk_path = out_path.with_suffix(out_path.suffix + ".sfdisk")
        proc = run(["sfdisk", "--dump", args.disk], check=False, dry_run=dry_run)
        if not dry_run:
            if proc.returncode != 0:
                print(f"Error: sfdisk could not read the partition table of {args.disk}.", file=sys.stderr)
                return 2
            sfdisk_path.write_text(proc.stdout, encoding="utf-8")
            layout_files.append(sfdisk_path)
            print(f"Partition table -> {sfdisk_path}")
        boot_path = out_path.with_suffix(out_path.suffix + ".bootsector.bin")
        run(
            ["dd", f"if={args.disk}", f"of={boot_path}", "bs=512", "count=2048", "status=none"],
            dry_run=dry_run,
        )
        if not dry_run:
            layout_files.append(boot_path)
            print(f"Boot sector (first 1 MiB) -> {boot_path}")

    verify_target = out_path.with_name(out_path.name + ".001") if args.volumes else out_path
    run(["7z", "t", str(verify_target)], dry_run=dry_run)

    if not dry_run:
        receipt = out_path.with_suffix(out_path.suffix + ".sha256")
        if args.volumes:
            targets = sorted(out_path.parent.glob(out_path.name + ".[0-9][0-9][0-9]"))
        else:
            targets = [out_path]
        targets.extend(layout_files)
        lines = [f"{sha256_file(t)}  {t.name}" for t in targets]
        receipt.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Verified archive receipt -> {receipt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
