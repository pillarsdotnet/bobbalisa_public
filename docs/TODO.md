# TODO

Work that is planned, understood, and waiting on something this repository
cannot do by itself - a reboot, a hardware change, an upstream release.

## Add `project` and `quota` to the root filesystem on the VPS and the home server

Both hosts need `tune2fs -O project,quota` run against an **unmounted** root
filesystem, which means booting each one from a rescue image and doing it from
there. `tune2fs` refuses both features on a mounted filesystem, and the root
filesystem cannot be unmounted on a running host, so there is no way to do this
from `Ansible` during a normal converge.

The payoff is a real directory quota, which replaces a workaround. The
repository-archive cache on the VPS is currently bounded by an `ext4`
image that claims its full size up front, mounted at the archive path (`roles/forgejo/tasks/archive-fs.yml`),
because that was the only mechanism available: a directory-scoped quota needs
the `project` feature, and a user quota would cap `forgejo.db` along with the
archives and so cause the failure it is meant to prevent. With `project` in
place the image, the loop device and the `fstab` entry all go away, and the cap
becomes a project id on one directory - adjustable with `setquota`, with no
space claimed up front and no filesystem to resize when the limit changes.

### What is already known about the VPS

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

the VPS is a `KVM` guest at a hosting provider, so "boot from a rescue
image" means attaching a rescue `ISO` in the provider's control panel and
working through the `VNC` console - there is no physical drive to put a disc
in, and no console access except that one.

### What still needs checking on the home server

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
filesystem, as does the VPS. Reaching 128 takes an explicit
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

## Enrol a `WebAuthn` second factor on the forge account

Needs a person at a browser with the authenticator present, which is why it is
here: a credential is created by the browser talking to the device, so there is
no `API` call and nothing `Ansible` can converge. `TOTP` was enrolled on
2026-12-10 and closes the gap that mattered; this is the increment on top.

**No separate hardware key is required.** The enrolment page's wording implies
a `USB` dongle, but a _platform_ authenticator counts: the `TPM` or fingerprint
reader in this workstation through `Chrome`, or a phone registered as a
passkey. A discrete key is worth having as the second credential, because a
platform authenticator is lost with the machine that holds it.

Register at least two credentials. One is a single point of failure, and the
recovery path for a locked-out account on a self-hosted forge is a shell on the
host that serves it.

### Why it matters here even with `TOTP` enrolled

The `HashiCorp` compromise of 2026-12-05 ran entirely on valid credentials,
so the credential is the thing left to harden. A `TOTP` code can be asked for
by a convincing page and relayed to the real one inside its thirty-second
window; a `WebAuthn` credential is bound to the origin that created it, and
signs nothing for a page that only looks right.

## Finish least-privilege scoping on the forge's `API` tokens

Needs a password and a live `TOTP` code typed by a person, so it cannot be
converged. Token creation is the one `API` operation this forge refuses to a
token: `POST /api/v1/users/{username}/tokens` accepts `BasicAuth` only, and
with `TOTP` enrolled that now also wants an `X-Gitea-OTP` header. Giving
`Ansible` the account password to automate this would cost more than it buys.

What is already done, on 2026-12-10: the two `Actions` secrets came down from
owner-wide to per-repository, so a workflow in an unrelated repository can no
longer read them (`scripts/scope-action-secrets.py`).

### What is left

| token                        | scope                                             | last used  | action                                   |
| ---------------------------- | ------------------------------------------------- | ---------- | ---------------------------------------- |
| `all-access`                 | `all`                                             | 2026-12-05 | find out what still uses it, then revoke |
| `estate-privacy-work`        | `write:package`, `write:repository`               | 2026-12-04 | revoke                                   |
| `estate-privacy-work-full`   | `write:package`, `write:repository`, `write:user` | 2026-12-04 | revoke                                   |
| `registry-upload-2026-10-30` | `write:package`                                   | daily      | rotate, scoped to repositories           |
| `apt-fleet-package-read`     | `read:package`                                    | daily      | leave; already minimal                   |

None of the five expires. The two `estate-privacy-work` tokens were six days
idle when this was written and one of them carries `write:user`, which is the
scope that would let a leaked token mint more tokens.

### The part worth knowing before doing it

**This forge can restrict a token to named repositories**, which the web
interface does not offer. `CreateAccessTokenOption` takes a `repositories`
array alongside `scopes`, so the replacement for `registry-upload` can be
confined to the repositories that actually publish packages rather than to
every repository the account owns. That turns a leaked publishing token from an
estate-wide problem into a per-repository one, and it is only reachable through
the `API`:

```sh
curl --fail-with-body -u "$USER" -H "X-Gitea-OTP: $OTP" \
  -X POST "https://forgejo.bobbalisa.org/api/v1/users/$USER/tokens" \
  -H 'Content-Type: application/json' --data @- <<'JSON'
{"name": "registry-upload-YYYY-MM-DD",
 "scopes": ["write:package"],
 "repositories": [{"owner": "pillarsdotnet", "name": "uv-debian"}]}
JSON
```

Rotate rather than re-scope: a token's scopes cannot be narrowed after it is
created, so the work is "create the replacement, write it into the secrets,
revoke the original" either way. `scripts/scope-action-secrets.py --apply` does
the middle step without the value ever reaching a terminal or a log.
