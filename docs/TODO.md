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

Everything above, on that host. It was down for a `CPU` replacement when this
was written, so none of it is measured there. The `inode` size matters most: if
its root filesystem was created with 128-byte `inodes` then `project` is not
available without a reformat, and the loopback image stays the mechanism on
whichever host runs the forge.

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
