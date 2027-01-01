# Sub-Zero by AArpotech1

`subzero` (formerly Shadow Zip) is a command line tool that takes a read-only shadow snapshot of a
Linux volume (LVM, Btrfs, or ZFS) or a plain hard-drive partition and compresses it with 7-Zip or zip,
recording a per-file SHA-256 manifest and a receipt for the finished archive.

## Install

From a checkout of this repository:

```sh
pip install .
```

Or, to keep it isolated from your system Python, with [pipx](https://pipx.pypa.io):

```sh
pipx install .
```

This installs the `shadowzip` command. It needs 7-Zip at run time
(`p7zip-full` or `7zip` package on most distros), and root privileges to take
snapshots.

## Usage

Always start with a dry run, which prints every command it would run and
changes nothing:

```sh
shadowzip --backend lvm --source vg0/root --output /backups/root.7z
```

Add `--execute` (as root) to actually take the snapshot and build the archive:

```sh
sudo shadowzip --backend lvm --source vg0/root --output /backups/root.7z
sudo shadowzip --backend btrfs --source /mnt/btrfs-root --output /backups/root.7z
sudo shadowzip --backend zfs --source tank/root --output /backups/root.7z
sudo shadowzip --backend lvm --source vg0/root --output /backups/root.zip --format zip --level 9
```

The reference test drive is a standard 100 GB hard drive. People run more
than a gigabyte — Sub-Zero gives them the terabyte they need. Turn your low
end system to a high end system — with adjustable sizes. To archive a
full 100 GB drive with its layout papers, in pieces that fit removable media:

```sh
sudo subzero --backend part --source /dev/sdz2 --output /backups/drive.7z --volumes 4g --disk /dev/sdz --execute
```

Options:

| Option | Meaning |
| --- | --- |
| `--backend` | `lvm`, `btrfs`, `zfs`, or `part` (required) |
| `--source` | `vg/lv` for LVM, mounted subvolume path for Btrfs, `pool/dataset` for ZFS, `/dev/sdXN` device for a plain partition (required) |
| `--output` | Archive path, `.7z` or `.zip` (required) |
| `--volumes` | Split the archive into volumes of this size each, e.g. `100m` or `4g` |
| `--disk` | Whole-disk device, e.g. `/dev/sdz`: also save its partition table (`.sfdisk`) and boot sector (`.bootsector.bin`, first 1 MiB) beside the archive |
| `--format` | `7z` (default) or `zip` |
| `--level` | Compression level 1-9, default 5 |
| `--lvm-size` | Reserve size for thick LVM snapshots, e.g. `5G`; omit for thin pools |
| `--execute` | Run for real instead of printing a dry run |

## What it writes

For an output of `/backups/root.7z`:

- `/backups/root.7z` — the compressed snapshot
- `/backups/root.7z.manifest.json` — path, size, and SHA-256 of every regular file in the snapshot
- `/backups/root.7z.sha256` — SHA-256 receipt of the archive itself

The snapshot is destroyed and its mount point removed when the run ends,
whether it succeeds or fails. Pseudo-filesystems (`proc`, `sys`, `dev`, `run`,
`tmp`, `mnt`, `media`) and swap files are excluded from both the manifest and
the archive.
