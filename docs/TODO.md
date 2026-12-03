# TODO

Work that is planned, understood, and waiting on something this repository
cannot do by itself - a reboot, a hardware change, an upstream release.

## Add `project` and `quota` to the root filesystem on `racknerd` and `homelab`

Both hosts need `tune2fs -O project,quota` run against an **unmounted** root
filesystem, which means booting each one from a rescue image and doing it from
there. `tune2fs` refuses both features on a mounted filesystem, and the root
filesystem cannot be unmounted on a running host, so there is no way to do this
from `Ansible` during a normal converge.

The payoff is a real directory quota, which replaces a workaround. The
repository-archive cache on `racknerd` is currently bounded by an `ext4`
image that claims its full size up front, mounted at the archive path (`roles/forgejo/tasks/archive-fs.yml`),
because that was the only mechanism available: a directory-scoped quota needs
the `project` feature, and a user quota would cap `forgejo.db` along with the
archives and so cause the failure it is meant to prevent. With `project` in
place the image, the loop device and the `fstab` entry all go away, and the cap
becomes a project id on one directory - adjustable with `setquota`, with no
space claimed up front and no filesystem to resize when the limit changes.

### What is already known about `racknerd`

Measured 2026-12-03:

|                   |                                        |
| ----------------- | -------------------------------------- |
| root device       | `/dev/vda2`, `ext4`, 125.4 GiB         |
| filesystem `UUID` | `3829960b-43f1-4d64-9bd9-2286e8c0345f` |
| `inode` size      | 256 bytes                              |
| `project` feature | absent                                 |
| `quota` feature   | absent                                 |
| `quota` package   | not installed                          |
| release           | `Ubuntu` 26.10, kernel 7.3.0           |

The `inode` size is the one precondition that could have ruled this out and
does not: a project id lives in the extra space of an `inode`, so `project`
needs at least 256 bytes there, and a filesystem created with 128-byte
`inodes` would have needed a reformat instead. These are 256.

`racknerd` is a `KVM` guest at a hosting provider, so "boot from a rescue
image" means attaching a rescue `ISO` in the provider's control panel and
working through the `VNC` console - there is no physical drive to put a disc
in, and no console access except that one.

### What still needs checking on `homelab`

The `inode` size is settled at 256 without being measured, so `project` is
available there and no reformat is needed. The host was down for a `CPU`
replacement when this was written, hence the inference; it is worth one command
when it comes back:

```sh
sudo tune2fs -l "$(findmnt -no SOURCE /)" | grep -E "Inode size|features"
```

The root filesystem was created by the `Kubuntu` 23.10 installer, which ships
`e2fsprogs` 1.47.0. Both `amd64` packages that release carried
(`1.47.0-1ubuntu1` and `1.47.0-2ubuntu1`) set `inode_size = 256` under
`[defaults]` in `/etc/mke2fs.conf`, and the only stanza overriding it to 128 is
`hurd`, which nothing on `x86` selects. The size-based stanzas that could catch
a small root partition - `small` and `floppy` - change `blocksize` and
`inode_ratio` only, so no partition size would have produced 128-byte `inodes`
either. No installer in the family passes `-I`: the workstation this was
written on, installed from a `Kubuntu` image, has a 256-byte `inode` root
filesystem, as does `racknerd`. Reaching 128 takes an explicit
`mkfs.ext4 -I 128` by hand.

What does still need measuring there is the rest of the table above - device,
`UUID`, which features are already present, whether the `quota` package is
installed.

### Procedure, per host

1. Note the root device and `UUID` from the running system, before rebooting -
   a rescue environment may enumerate devices differently.
2. Boot the rescue image. Do not mount the root filesystem.
3. `fsck -f` the root filesystem. `tune2fs` will refuse a filesystem it
   considers unclean, and this also makes the before state explicit.
4. `tune2fs -O project,quota /dev/...`
5. `fsck -f` again, which is what writes the new quota `inodes`.
6. Reboot into the installed system and confirm the features are present.
7. Add `prjquota` to the mount options for the root filesystem and install the
   `quota` package.

### What changes in this repository afterwards

`roles/forgejo` is the only consumer. `forgejo_archive_fs_enabled` stays as the
fallback for a host without the feature, and a second mechanism is added that
sets a project id on the archive directory with the inherit flag, plus a block
limit from the same percentage-of-disk calculation and the same minimum-free
floor that the image sizing uses today. Hosts migrate one at a time: unmount
the image, set the project id, delete the image, flip the variable.
