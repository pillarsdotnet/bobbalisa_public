# TODO

Work that is planned, understood, and waiting on something this repository
cannot do by itself - a reboot, a hardware change, an upstream release.

## Add `project` and `quota` to the root filesystem on the home server

**The VPS is done, 2026-12-15.** `/dev/vda2` carries both features, the
filesystem is clean, and `repquota -P /` accounts real usage per project id.
`roles/quota` now owns the rest of it and `host_vars/racknerd.yml` turns it on.

What that cost, and what it taught, because the home server has the same two
traps ahead of it:

- **The provider never presented the `ISO` to the guest.** `/dev/sr0` reported
  no medium before a reboot and after it, with the image supposedly attached:
  no size from `blockdev`, no `ID_CDROM_MEDIA` from `udev`, zero bytes read. A
  guest-initiated reboot does not relaunch `QEMU`, so a panel attach may need a
  full stop and start. The way through was to skip virtual media entirely -
  copy the image's kernel and 2 MiB `initramfs` into `/boot`, add a **one-shot**
  `GRUB` entry, and `grub-reboot` it. The entry file is numbered **45**, after
  `10_linux`, because `GRUB_DEFAULT=0` takes the first entry and a lower number
  would make the enabler the default on every boot.
- **`quota=reboot` is what made it unattended.** The image powers off by
  default, which is right for removable media and wrong for a guest whose power
  button lives in a control panel. With a one-shot entry a reboot is safe, and
  the host came back by itself in 168 seconds.
- **The command line was never read before this.** `quota=manual` had been in
  the boot menu since the image was first built, and the init never looked at
  `/proc/cmdline`, so the entry offering "touch nothing automatically" enabled
  the features exactly like the default one. Every test had taken the default.
- **Accounting is not enforcement, and this is the trap to remember.** With
  both features present and `prjquota` in `fstab`, `repquota` reported usage
  correctly while an unprivileged writer put 6148 blocks into a project whose
  hard limit was 2048 - `conv=fsync`, exit 0, no error. `quotaon -P /` fixed it
  at once: the same write then failed with `dd: IO error: Disk quota exceeded`
  after 1 MiB. `ext4` separates the two, and on a host whose kernel command
  line says `root=UUID=... ro` the option only ever arrives on the **remount**
  that `systemd-remount-fs.service` performs - which enables usage and not
  limits. `rootflags=` does not help, because that first mount is read-only.
  `roles/quota` ships a unit that runs `quotaon -P /` for exactly this reason.
- **`ansible.posix.mount` writes `0` for `dump` and `passno` when they are
  omitted**, which turned `/dev/vda2 / ext4 defaults 0 1` into `... 0 0` and
  quietly took the root filesystem out of the boot-time `fsck`. The role sets
  both explicitly now.

Two checks that are worth repeating on any host: `/tmp` is `tmpfs`, so a
`chattr -p` test there fails with "Operation not supported" and proves nothing;
and root holds `CAP_SYS_RESOURCE`, so an enforcement test must run as an
unprivileged user or it writes straight through the limit.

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

### Procedure, as it actually ran on the VPS

Steps 2 to 5 are the image's own work; nothing is typed at a console.

1. Note the root device and `UUID` from the running system, before rebooting -
   a rescue environment may enumerate devices differently.
2. Boot the image. On the home server that is the `USB` stick. If a guest
   cannot be made to boot removable media, copy `/boot/vmlinuz` and
   `/boot/initrd.img` out of the `ISO` into the host's own `/boot`, add a
   `GRUB` entry numbered above `10_linux` passing `quota=reboot`, and arm it
   for one boot with `grub-reboot <id>`.
3. `fsck -f` the root filesystem. `tune2fs` will refuse a filesystem it
   considers unclean, and this also makes the before state explicit.
4. `tune2fs -O project,quota /dev/...`
5. `fsck -f` again, which is what writes the new quota `inodes`.
6. Back in the installed system, confirm both features are present and the
   filesystem is clean.
7. Set `quota_enabled` and `quota_root_fstab_options` for the host and run
   `--tags quota`. Do not stop at `repquota` reporting usage: write past a
   hard limit **as an unprivileged user** and confirm it fails.

### What changes in this repository afterwards

`roles/forgejo` is the only consumer. `forgejo_archive_fs_enabled` stays as the
fallback for a host without the feature, and a second mechanism is added that
sets a project id on the archive directory with the inherit flag, plus a block
limit from the same percentage-of-disk calculation and the same minimum-free
floor that the image sizing uses today. Hosts migrate one at a time: unmount
the image, set the project id, delete the image, flip the variable.

## Decide how the VPS resolves names before `headscale` is up

`headscale` could not start after the 2026-12-15 reboot, and could not have
recovered on its own. The deadlock is closed: the VPS resolves only through
the `tailnet` (`100.100.100.100` and `fd7a:115c:a1e0::53` are its whole
`resolv.conf`), `headscale` will not start until it resolves
`controlplane.tailscale.com` for a `DERP` map, and that name resolves only
over the `tailnet` whose control server is `headscale` itself, on that same
host. `tailscaled` sat logged out reporting "fetch control key: 502 Bad
Gateway" - its own control plane answering its own absence. Restart counter
reached 13.

**It is running again on a fix that is not durable.** `/etc/resolv.conf` now
holds the host's own pre-tailscale servers, kept at
`/etc/resolv.pre-tailscale-backup.conf` since September 2025, and with those
in place `headscale` started, nodes reconnected and `vpn.bobbalisa.org`
answers. But `tailscaled` rewrites that file whenever `DNS` configuration
changes, and it restores the backup only on a clean stop. The next unclean
reboot deadlocks again.

**This sits upstream of the home server's boot**, which unseals `OpenBao`
against the transit instance on the VPS, so it is not that host's problem alone.

Two ways out, and they trade against each other:

- **`tailscale set --accept-dns=false` on the VPS.** The host running the
  control plane stops depending on the `tailnet` for its own resolution, and
  `tailscaled` stops touching `resolv.conf` at all. It costs that host
  `MagicDNS`, which matters more since the `tailnet` names added on 2026-12-14
  (`tailscale_resolver_domains`).
- **A `DERP` map `headscale` does not fetch**: a static `derp.paths` file, or
  its embedded `DERP` server, so startup needs no external lookup. Keeps
  `MagicDNS` and costs more configuration.

Whichever is chosen, prove it by rebooting with the `tailnet`-only
`resolv.conf` in place, not by reasoning about it. The failure only appears
on a boot that starts from a cold `tailnet`.

## Tidy what the failover teardown left behind

Nothing fails over between the VPS and the home server as of 2026-12-15, and
the hourly copy to the home server is the whole disaster plan now. Two loose ends
that are not urgent and are not nothing:

- **The home server still holds its own `/var/lib/home-library/library.db`**,
  970,752 bytes, from when it ran the app as a standby. Its socket and
  service are disabled now, so nothing serves it, but anyone who re-enables
  that socket gets a stale library rather than an error. The current copy is
  beside it under `standby/`. Deleting or renaming the old one is a decision
  about data, which is why it is written here rather than done.
- **`library_peer_enabled` is still true on the laptop host**, which held a
  copy that stopped being written when the peer moved. It is content-identical
  to the live database today only because nobody has edited the library since
  30 November, and it will drift from here. Either point a second copy at it
  deliberately or turn the role off; what it must not stay is a copy that
  looks like a backup and is not being written.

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
- **The teardown crash is gone, and `KillSignal` with it.** `airsane`
  0.4.16-4 stops naming a signal, because `SIGTERM` is enough once `HPLIP` is
  not in the way. Measured on `acermagic` with the published package: four
  stops at **19, 24, 19 and 18 milliseconds**, every one `Result=success`,
  nothing left in `systemctl --failed`, and no core dump since the purge.
  `TimeoutStopSec` stays at 20s with a new job - capping a regression rather
  than bounding a known-broken teardown. The package also still ships
  `--no-start`, so an upgrade leaves the service down until something starts
  it.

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

After the purge, with `0.4.16-4` installed from the registry: **118
descriptors at rest and 118 after each of three reloads**, `libcups` absent
from the process map, and the scanner still listed.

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
