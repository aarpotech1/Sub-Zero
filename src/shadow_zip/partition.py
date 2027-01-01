"""Partition maker for Sub-Zero: carve a partition of a chosen size.

The maker plans first and prints every command, like the rest of
Sub-Zero: a dry run changes nothing. A real run is refused while the
target disk is mounted anywhere, and every step goes through the same
``run`` printer as the snapshot engine, so what was printed is what ran.
"""

from __future__ import annotations

import re
from pathlib import Path

_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([kmgt])(i?b)?$", re.IGNORECASE)
_UNIT_MIB = {"k": 1.0 / 1024.0, "m": 1.0, "g": 1024.0, "t": 1024.0 * 1024.0}

# Filesystems the maker can lay down, mapped to their mkfs program.
# "none" carves the partition and formats nothing.
FILESYSTEMS = {
    "ext4": "mkfs.ext4",
    "xfs": "mkfs.xfs",
    "btrfs": "mkfs.btrfs",
    "fat32": "mkfs.vfat",
    "none": None,
}


def parse_size_mib(text: str) -> int:
    """Parse a size like ``512M``, ``50G`` or ``2T`` into whole MiB."""
    m = _SIZE_RE.match(text.strip())
    if not m:
        raise ValueError(f"size must be a number with a unit (512M, 50G, 2T), got: {text}")
    mib = float(m.group(1)) * _UNIT_MIB[m.group(2).lower()]
    if mib < 1:
        raise ValueError(f"partition size must be at least 1 MiB, got: {text}")
    return int(round(mib))


def partition_device(disk: str, number: int) -> str:
    """Device path of partition ``number`` on ``disk`` (/dev/sdz1, /dev/nvme0n1p1)."""
    base = Path(disk).name
    sep = "p" if base[-1:].isdigit() else ""
    return f"{disk}{sep}{number}"


def next_partition_number(disk: str) -> int:
    """First free partition number on ``disk``, read from /sys (read-only)."""
    block = Path("/sys/block") / Path(disk).name
    numbers: list[int] = []
    if block.is_dir():
        for child in block.iterdir():
            marker = child / "partition"
            if marker.is_file():
                try:
                    numbers.append(int(marker.read_text(encoding="utf-8").strip()))
                except (OSError, ValueError):
                    continue
    return (max(numbers) + 1) if numbers else 1


def mounted_devices() -> set[str]:
    """Block devices currently mounted, from /proc/mounts (read-only)."""
    devices: set[str] = set()
    try:
        lines = Path("/proc/mounts").read_text(encoding="utf-8").splitlines()
    except OSError:
        return devices
    for line in lines:
        fields = line.split()
        if fields and fields[0].startswith("/dev/"):
            devices.add(fields[0])
    return devices


def disk_in_use(disk: str) -> bool:
    """True when the disk itself or any of its partitions is mounted."""
    for dev in mounted_devices():
        if dev == disk:
            return True
        if dev.startswith(disk):
            rest = dev[len(disk):]
            if rest.isdigit() or (rest.startswith("p") and rest[1:].isdigit()):
                return True
    return False


def build_plan(
    disk: str,
    size_mib: int,
    fs: str = "ext4",
    label: str | None = None,
    start_mib: int = 1,
    new_table: bool = False,
) -> tuple[str, list[list[str]]]:
    """Return (new partition device, command list) for the partition maker.

    The plan adds one partition in the disk's free space starting at
    ``start_mib`` (1 MiB by default, for alignment). With ``new_table``
    the plan first writes a fresh GPT label — that erases the disk's
    existing partition table, so it is never the default.
    """
    if fs not in FILESYSTEMS:
        raise ValueError(f"unsupported filesystem: {fs} (choose from {', '.join(FILESYSTEMS)})")
    number = next_partition_number(disk)
    device = partition_device(disk, number)
    end_mib = start_mib + size_mib
    commands: list[list[str]] = []
    if new_table:
        commands.append(["parted", "-s", disk, "mklabel", "gpt"])
    mkpart = ["parted", "-s", disk, "mkpart", "primary"]
    if fs != "none":
        mkpart.append(fs)
    mkpart.extend([f"{start_mib}MiB", f"{end_mib}MiB"])
    commands.append(mkpart)
    commands.append(["partprobe", disk])
    mkfs_program = FILESYSTEMS[fs]
    if mkfs_program is not None:
        mkfs = [mkfs_program]
        if label:
            mkfs.extend(["-L", label])
        mkfs.append(device)
        commands.append(mkfs)
    return device, commands
