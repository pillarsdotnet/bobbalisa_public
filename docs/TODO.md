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

Re-measured 2026-12-15, which corrected the size and added the firmware mode:

|                   |                                            |
| ----------------- | ------------------------------------------ |
| root device       | `/dev/vda2`, `ext4`, 127.5 GiB             |
| filesystem `UUID` | `3829960b-43f1-4d64-9bd9-2286e8c0345f`     |
| block size        | 4096, 33,422,528 blocks                    |
| `inode` size      | 256 bytes                                  |
| `project` feature | absent                                     |
| `quota` feature   | absent                                     |
| `quota` package   | not installed                              |
| firmware          | `BIOS`, with a 1 MiB `BIOS` boot partition |
| root `fstab` line | `/dev/vda2 / ext4 defaults 0 1`, by device |
| release           | `Ubuntu` 26.10, kernel 7.3.0               |

The `inode` size is the one precondition that could have ruled this out and
does not: a project id lives in the extra space of an `inode`, so `project`
needs at least 256 bytes there, and a filesystem created with 128-byte
`inodes` would have needed a reformat instead. These are 256.

the VPS is a `KVM` guest at a hosting provider, so "boot from a rescue
image" means attaching a rescue `ISO` in the provider's control panel and
working through the `VNC` console - there is no physical drive to put a disc
in, and no console access except that one.

**That `ISO` is built and tested**, at `~/iso/` on the workstation, and
`tools/build-quota-iso.sh` is what made it. It is 24 MiB: a stock kernel and a
2 MiB `initramfs` holding `busybox`, `tune2fs`, `e2fsck`, `dumpe2fs` and
`blkid`, and nothing else - no service manager, no network, no login.
`virtio_blk`, `ext4` and `sysrq` are compiled into the kernel, so there are no
modules and no `udev`. It boots, enables the two features on **one**
filesystem named by `UUID`, reports to both the `VNC` and serial consoles, and
powers the machine off.

It was handed to the provider over `HTTPS` from `homelab`, through
`calibre_nginx_static_files` - see `host_vars/homelab.yml`, which says to
withdraw that entry once the mount is confirmed.

The `UUID` is the whole safety model: nothing takes a device from the kernel
command line, enumerates disks or guesses. Three measured runs under `QEMU`
against disks carrying the real `UUID`:

| case                           | result                                                             |
| ------------------------------ | ------------------------------------------------------------------ |
| features absent                | both set, filesystem clean, data intact, `mount -o prjquota` works |
| booted a second time           | `ALREADY DONE`, nothing changed                                    |
| a disk with a different `UUID` | byte-for-byte unchanged (`md5sum` before and after)                |

It deliberately does **not** mount the filesystem. An earlier version did, to
leave a copy of its log there, and that first mount after the feature change
failed with `Failed to enable quota tracking (type=0, err=-3, ino=3)` while
the filesystem was in fact sound and mounted cleanly every time afterwards. A
warning like that beside the word `SUCCESS` is worse than no log, so
`tune2fs` and `e2fsck` are now the only things in the image that touch a disk.
Verification is `tune2fs -l /dev/vda2` once the machine is back.

It is `BIOS` only, which is what this guest is. A `UEFI` guest would need an
`EFI` `El Torito` image, and `grub-mkrescue` needs `mtools` installed to build
one.

### The home server's image, which needs more of everything

Built the same day by the same script and written to a `USB` stick rather than
attached to a hypervisor, because this one is a physical machine. It is 34 MiB
and a 4.5 MiB `initramfs`, and the difference is all storage:

- **`UEFI` and `BIOS` both**, since the machine boots `UEFI` with Secure Boot
  disabled. `grub-mkrescue` makes that one hybrid file, which is also what
  makes it `dd`-able to a stick.
- **`NVMe` is a module here**, not built in like `virtio_blk`:
  `CONFIG_BLK_DEV_NVME=m`. Four of them load in dependency order -
  `nvme-keyring`, `nvme-auth`, `nvme-core`, `nvme` - because there is no `udev`
  to work the order out and `busybox insmod` cannot read a `.zst`, so the
  builder decompresses them.
- **The root filesystem is `LVM`** across four `NVMe` drives, so the image
  carries `lvm` and activates the volume groups first. `udev_sync` and
  `udev_rules` are both turned off in that call, which is not a preference:
  `lvm` otherwise waits for a `udev` that is not there, and the default is a
  hang rather than an error.

**Budget hours, not minutes.** This filesystem is 7.4 TiB with 247,431,168
`inodes`, and `e2fsck -f` runs over all of it **twice**. The console says so.

Tested under `QEMU` with `OVMF` firmware and four emulated `NVMe` drives
carrying a real volume group:

| case                                 | result                                              |
| ------------------------------------ | --------------------------------------------------- |
| `UEFI`, four drives, features absent | both set, clean, data intact, `prjquota` mounts     |
| `BIOS` firmware, same image          | boots, all four modules load                        |
| booted again, four drives            | `ALREADY DONE`, nothing changed                     |
| one drive of four, incomplete `VG`   | `NOTHING DONE` - an incomplete group is not touched |
| a disk with a different `UUID`       | byte-for-byte unchanged                             |

### What is already known about the home server

Measured 2026-12-15, once the host was back from its `CPU` replacement:

|                   |                                         |
| ----------------- | --------------------------------------- |
| root device       | `/dev/mapper/lab-root`, `ext4`, 7.3 TiB |
| filesystem `UUID` | `ceefb970-17c0-4159-aae6-8e2b5e092ee1`  |
| `inode` size      | 256 bytes                               |
| `project` feature | absent                                  |
| `quota` feature   | absent                                  |
| `quota` package   | not installed                           |
| mount options     | `rw,relatime,errors=remount-ro`         |
| release           | `Ubuntu` 26.10, kernel 7.3.0            |

The 256-byte `inode` size was inferred before it could be measured, from what
`e2fsprogs` 1.47.0 defaults to; the measurement agrees, so no reformat is
needed here either.

**The root filesystem is on `LVM`, unlike the one on the VPS.** A rescue
environment will not see `/dev/mapper/lab-root` until the volume group is
activated, so `vgchange -ay` comes before step 3 and the device path is the
mapper name rather than a partition. `findmnt` also reports `needs_recovery`
in the feature list, which is what a mounted `ext4` always shows - the
`fsck -f` in step 3 is what settles whether that means anything.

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

**`MIRROR_TOKEN` expires 2027-03-10, and all 28 mirrors stop pushing that
day.** The replacement is a fine-grained GitHub token, so unlike the classic
one it replaced it cannot outlive its own review; the price of that is a date
somebody has to keep. Renewing is the same work as the first time: create it
over the 28 repositories listed below with `Contents` and `Workflows` write and
nothing else, write it to `~/MIRROR_TOKEN` on the host that runs the script,
then

```sh
MIRROR_TOKEN_VALUE=$(tr -d '\r\n' < ~/MIRROR_TOKEN) \
  ./scripts/scope-action-secrets.py --secret MIRROR_TOKEN --apply --verify
```

Both `Actions` secrets came down from owner-wide to per-repository on
2026-12-10, and nothing is left at owner level: `REGISTRY_TOKEN` is placed
individually in 39 repositories and `MIRROR_TOKEN` in 28. A workflow in an
unrelated repository can no longer read either one.

### What is left

| token                      | scope                                             | last used  | action                                   |
| -------------------------- | ------------------------------------------------- | ---------- | ---------------------------------------- |
| `all-access`               | `all`                                             | 2026-12-05 | find out what still uses it, then revoke |
| `estate-privacy-work`      | `write:package`, `write:repository`               | 2026-12-04 | revoke                                   |
| `estate-privacy-work-full` | `write:package`, `write:repository`, `write:user` | 2026-12-04 | revoke                                   |
| `apt-fleet-package-read`   | `read:package`                                    | daily      | leave; already minimal                   |

None of the four expires. One `estate-privacy-work` token carries `write:user`,
which is the scope that lets a leaked token mint more tokens.

### The forge can mint a token; only a person can retire one

`forgejo admin user generate-access-token -u <user> -t <name> --scopes <list>
--raw` runs on the host as the service account, so creating a replacement needs
neither the account password nor a live `TOTP` code. **Revocation has no such
path.** `DELETE /api/v1/users/{username}/tokens/{id}` answers 401 to a token
however that token is scoped, by name or by numeric id alike, and no `admin`
subcommand deletes one. Measured on 2026-12-10, after a rotation left ten
tokens behind that the forge could create and could not remove.

So plan a rotation as two halves: the scripted half that mints and places, and
a pass through Settings then Applications afterwards. Mint one token for the
whole job rather than one per attempt.

### Scoping a token to named repositories

**This forge can confine a token to named repositories**, which neither the web
interface nor the `admin` subcommand offers. `CreateAccessTokenOption` takes a
`repositories` array alongside `scopes`, so a publishing token can be held to
the repositories that actually publish. It is reachable only through the `API`,
which means `BasicAuth` and an `X-Gitea-OTP` header:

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
revoke the original" either way.

### The 28 repositories the mirror token covers

As of 2026-12-10, from the forge rather than from a checkout - a directory name
is not a repository name, and two of these are not checked out at all:

```text
airsane   bobbalisa_public   braces    camera-sign   claude-code
Crosspoint   epub-shrink   filter-rspamd-debian   fnm   forgejo
gimp-deb   helm   library   libuv1   make_fillable   md2docx
node-braces   nodejs   oauth2-proxy   pioarduino   platformio
PSScriptAnalyzer   python-ajsonrpc   python-kasa   python-mashumaro
timesheet   vale   vips
```

Three traps in that list, all of which cost a failed push the first time:

- **GitHub's repository picker shows only the first 20** and gives no sign
  there are more. Type each remaining name into its search box.
- **`Crosspoint` carries a capital C on GitHub.** The forge holds bare repository
  directories in lower case, so a list read off the disk spells it wrongly.
- **`braces` and `node-braces` are different repositories**, and both mirror.

Eight of the 28 push `.github/workflows` files, which is why the token needs
`Workflows` write and not `Contents` alone: `braces`, `Crosspoint`,
`filter-rspamd-debian`, `library`, `node-braces`, `PSScriptAnalyzer`,
`python-kasa` and `timesheet`. Without it GitHub refuses those pushes and the
other twenty keep working, which is the kind of partial failure worth knowing
in advance.

## Finish the `airsaned` descriptor-leak work

**The leak is fixed.** 75 descriptors a reload became one, in commit `9ad3d3a`
of the `airsane` repository: `sanecpp::init` was declared inside the do/while
loop in `Server::run`, so every reload ran `sane_exit()` and `sane_init()`
again and each cycle stranded a `libusb` context per USB-capable backend.
Hoisting it to function scope is the whole patch. What is left is
follow-through, and the first item is the one with a trap in it.

- **The bandage is off.** `printing_airsane_limit_nofile` came back to 1024 on
  2026-12-15, which is `systemd`'s own default, and the role no longer claims
  the leak is unfixed. 1024 against 120 descriptors at rest is about 900
  reloads, the survivability 65536 bought before the fix. The hard limit stays
  at 524288 so `prlimit --nofile` can still raise a running process; that lever
  was tested rather than assumed, 1024 up to 4096 and back. Corrected in the
  same pass: 524288 is `systemd`'s default, not a value the package ships -
  the package sets no `LimitNOFILE` at all - and narrowing
  `printing_sane_disabled_backends` no longer buys descriptors, since that win
  was per backend per reload and went away with the leak. The reason not to
  reach for it stands, because `saned` still `SEGV`s on an empty local list.
- **Both upstream reports are filed.** The `sane-backends` fault was already
  open - [issue 788][sane-788], since 2024-12-27 - so it got a comment
  confirming it still happens in 1.4.0 and what it costs a daemon, rather than
  a duplicate. `AirSane` is [issue 154][airsane-154], filed 2026-12-15 once a
  working `GitHub` token existed again, and `debian/patches` names it in
  `Forwarded:`. The issue offers a pull request, which has not been opened:
  that means forking the repository, so it is a decision rather than a step.

[sane-788]: https://gitlab.com/sane-project/backends/-/issues/788
[airsane-154]: https://github.com/SimulPiscator/AirSane/issues/154

- **The last socket a reload was `HP`'s backend, and it is gone.** See the
  section below; the whole `HPLIP` stack is purged fleet-wide by
  `sources_absent_packages`.
- **The `hotplug` path is proved only halfway.** Enumeration still runs and
  the scanner is still found after each one, measured. Unplugging the scanner,
  reloading, plugging it back in and reloading needs hands on the machine and
  has not been done.
- **The teardown `SEGV` is avoided rather than fixed**, and the difference
  matters. It was `HPLIP` too, so with that stack gone `SIGTERM` alone ends
  `airsaned` in two seconds. The package still ships `KillSignal=SIGKILL`,
  which `systemctl` records as a `failed` stop every single time - that could
  now go back to `SIGTERM` and give clean stops, and the reason it has not is
  that nobody has decided whether to trust one host's measurement for a
  package. The package also ships `--no-start`, so an upgrade still leaves the
  service down until something starts it.

### What is measured

On `acermagic`, all 77 of this host's backends enabled, `--debug=true` on
through `printing_airsane_debug`:

| reloads | before (0.4.16-2) | after (0.4.16-3) |
| ------- | ----------------- | ---------------- |
| at rest | 120               | 123              |
| one     | 195               | 124              |
| two     | 270               | 125              |
| three   | 345               | 126              |

Before, 74 of each 75 were an `eventfd` and a `timerfd` in 37 pairs - what a
`libusb` context holds, and close to the number of USB-capable backends in
that list: 43 of the 77 link against it. After, both sit unchanged at their
at-rest counts.

That `after` column was measured twice - against a package built on the
workstation, and again against the one `CI` published, installed from the
registry the ordinary way. The second run read 120 at rest and 121, 122, 123,
with the scanner still listed on the web interface and the `eSCL` endpoint
answering 200.

The journal settles the mechanism rather than inferring it. Before:

```text
sane_init(nullptr, nullptr)
sane_exit()
sane_init(nullptr, nullptr)
```

After: `sane_init` once and `sane_exit` not at all. So the teardown really did
run and really did not release them, which puts the underlying fault in
`sane-backends` - a backend whose own `sane_exit` leaves its `libusb` context
behind when `dll` unloads the library, after which the next `sane_init` loads
a fresh copy with fresh static state and allocates another.

### `HP`'s backend was the rest of it, and `HPLIP` is off the fleet now

**One backend caused both remaining bugs.** `libsane-hpaio` is the only `SANE`
backend here that links `libcups`, and on every `sane_get_devices` it opened a
connection to `/run/cups/cups.sock` and never closed it. `cupsd` closes its
end properly, so nothing else on the host grows and the orphans are visible
only as a peer of `0` in `ss -x` - which is why looking at other processes
found nothing.

Measured on `acermagic` 2026-12-15, ten reloads broken down by descriptor
type, which is what identified it:

| type      | at rest | after ten reloads |
| --------- | ------- | ----------------- |
| `eventfd` | 44      | 44                |
| `timerfd` | 43      | 43                |
| pipe      | 12      | 12                |
| `TCP`     | 13      | 13                |
| `unix`    | 20      | **30**            |

Then `strace` over one reload, matching every `AF_UNIX` socket against its
`close()`: four to `/run/dbus/system_bus_socket`, all closed, and one to
`/run/cups/cups.sock`, never closed.

With `#hpaio` the count is **flat** - 118 across four samples - and
`libcups.so.2` is no longer mapped into the process. `SIGTERM` alone then
ended the daemon in two seconds, where before it hung to the stop timeout and
`SEGV`ed in `std::thread::join`. [`HPLIP` bug 1315858][hplip-1315858] explains
both and is marked **Won't Fix**: `libcups` is not `dlopen`/`dlclose` safe and
segfaults in `__nptl_deallocate_tsd` when the calling thread is joined.

No host on this fleet has any `HP` hardware - no `HP` on any `USB` bus, no
`HP` queue in any `cupsd`, checked on all four Linux hosts - and `hplip` was
`apt-mark manual` on each, so apt was never going to resolve it away. It is
now in `sources_absent_packages`, which purges `hplip`, `hplip-data`,
`printer-driver-hpcups`, `libsane-hpaio` and `libhpmud0` and nothing else.
Done on all four 2026-12-15, with `dpkg` reporting `unknown ok not-installed`
and `/etc/sane.d/dll.d` down to `airscan` alone.

A list rather than a one-off purge because **it can come back on its own**:
`kubuntu-desktop` recommends `hplip`. `printing_sane_disabled_backends` on
`acermagic` is the second line of defence for the window between that and the
next converge, and the host that scans is the one where it would cost
something.

#### If an `HP` printer or scanner is ever bought, this bug comes back

**Then it has to be fixed rather than avoided, and nothing upstream is
coming.** The one report that names the mechanism is closed as Won't Fix, so
reinstalling `HPLIP` means taking the leak and the teardown crash back with
it. What that would cost:

- **Scanning.** `libsane-hpaio` leaks a descriptor per `sane_get_devices`,
  which means per `airsaned` reload, forever. The soft limit is back at 1024,
  so about 900 reloads.
- **Stopping.** The `SIGKILL` in the package is not cosmetic while `HPLIP` is
  installed; it is the only thing that ends the daemon.
- **The way out, in order of preference:** keep `HPLIP` for printing but
  disable only the `SANE` backend - `printing_sane_disabled_backends` does
  that, and it now reaches `dll.d` where `hpaio` is actually declared; patch
  `libsane-hpaio` to close its `CUPS` connection and carry the patch the way
  `airsane` carries its own; or confine the `HP` device to its own host.

[hplip-1315858]: https://bugs.launchpad.net/hplip/+bug/1315858

### What was ruled out along the way

Worth keeping, because each of these looked right first:

- **The `pixma` broadcast sockets**, from the `bjnp` bind errors in the log.
  The process holds no `UDP` socket at all.
- **The scan path.** Three real scans left the count flat.
- **Time.** An idle process is flat over a minute, and 20 `eSCL` requests
  changed nothing. Only a reload leaked.
- **The `mDNS` publisher.** `MdnsPublisher` is a member of `Server`, so its
  `avahi_threaded_poll` is created once for the process.

## A system image missed while the laptop is away is missed for a month

`lisa-worktop` images itself to `\\acermagic\lghvincent-windowsimage` on the
first of each month at 01:00, and that share is on the `LAN` only - as of
2026-12-15 the server serves `SMB` on `wlp1s0` and loopback, and the client
resolves `acermagic` to `10.0.0.9` rather than to a `tailnet` address. Away
from the house, the image cannot run and should not.

**The gap is that it fails quietly.** `start_when_available` re-runs a trigger
the machine _slept through_, but a run that fired and failed is a run that
happened: `net use` returns non-zero, the script throws, writes `FAILED` to
`image-backup-status.txt` and exits 1, and Task Scheduler waits until the
first of next month. Two months away is two months with no image and nothing
that says so out loud.

Options, cheapest first:

- A second monthly trigger a week later, which costs nothing when the first
  one worked: the script already refuses to start beside a running job, and
  `wbadmin` overwrites rather than accumulates.
- Have the script report rather than only record - the estate has mail on
  `racknerd`, and a `FAILED` status file is only useful to somebody who looks.
- Trigger on connecting to the home network instead of on a date.

## Take `homelab`'s leftover Kubernetes routes out

`/etc/netplan/91-k8s-routes.yaml` was deleted on 2026-12-14, with copies at
`/root/91-k8s-routes.yaml.deleted-2026-12-14` and
`...before-dns-fix-2026-12-14`. Deleting it was the point - it was hand
written, sorted after the generated files, and silently overrode the search
domain `Ansible` sets on the wireless profile, so every `nmcli` change the
resolver role made was reverted on the next regeneration.

**The routes it was named for outlived it.** `netplan` had already absorbed
them into both generated files, so `10.0.0.7/32` and `10.254.0.1/32 via
10.0.0.7` are still in `/etc/netplan/90-NM-*.yaml` and still in the kernel's
table on both interfaces. Kubernetes no longer runs on that host, so they
point at nothing and should go - but they are in files `NetworkManager`
regenerates, so removing them means removing them from the connection
(`nmcli connection modify ... -ipv4.routes ...`) rather than editing a file.

Worth doing in the same pass: that file also held the wireless passphrase in
cleartext, and the two copies in `/root` still do.

## Give `bobse16` a public name, or decide it should not have one

`homelab.bobbalisa.org` and `acermagic.bobbalisa.org` resolve to the router's
`WAN` address from outside the house, through `CNAME`s in the `HE` zone.
`bobse16.bobbalisa.org` was added to the router on 2026-12-14 and answers
`10.0.0.8` from inside, but has no record at all from outside.

That is a real asymmetry and it may well be the right one - it is a laptop,
not a server, and nothing outside needs to reach it. The point of this entry is
that it should be a decision rather than an oversight, and that the `HE` zone
is edited outside this repository, so nothing here will converge it either way.
