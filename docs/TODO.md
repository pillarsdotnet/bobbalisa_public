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

## Plug `airsaned`'s descriptor leak in its source rather than around it

`airsaned` leaks 75 file descriptors every time it reloads, and the most
likely fix is one line of its own source: `server/server.cpp` constructs
`sanecpp::init saneinit` **inside** the reload loop, so every reload tears the
whole `SANE` layer down and builds it again. Hoisting that object out of the
loop would make the process hold one `SANE` initialisation for its lifetime
and give a reload nothing to leak. It is here because testing it needs a
rebuilt package from the `airsane` repository and a host that can be taken
down to install it, and because `roles/printing` currently survives the leak
instead of curing it - `printing_airsane_restart` and
`printing_airsane_limit_nofile` buy about 870 reloads and a ten-second
recovery, which is a bandage.

### What is measured

On `acermagic`, 2026-12-11, three `systemctl reload airsaned` against one
process with all 77 of this host's `SANE` backends enabled:

| after       | descriptors | change |
| ----------- | ----------- | ------ |
| at rest     | 120         | -      |
| one reload  | 195         | +75    |
| two reloads | 270         | +75    |
| three       | 345         | +75    |

Of the 75, 74 are an `eventfd` and a `timerfd` each, 37 pairs of them:
`eventfd` went 44 to 155 and `timerfd` 43 to 154 across the three. One such
pair is what a `libusb` context holds, and 37 is close to the number of
USB-capable backends in that list, so what leaks is one `libusb` context per
USB-capable backend per reload. With `escl` and `airscan` as the only two
backends the same process sat at 33 descriptors and leaked one a reload.

### What is ruled out

- **The `pixma` broadcast sockets.** The first guess, from the `bjnp` bind
  errors in the log, and wrong: the process holds no `UDP` socket at all.
- **The scan path.** Three real scans left the count flat at 120.
- **Time.** An idle process is flat over a minute; 20 `eSCL` requests changed
  nothing. Only a reload leaks.
- **The `mDNS` publisher.** `MdnsPublisher` is a member of `Server`
  (`server/server.h`), so its `avahi_threaded_poll` is created once for the
  process and not once per reload.

### Why the loop is the suspect

`sanecpp` reference-counts the initialisation (`sanecpp/sanecpp.cpp`, around
lines 90 to 121): the first `init` object calls `sane_init` and the last one
destroyed calls `sane_exit`. The loop in `Server::run` creates one per
iteration, and upstream means it to - the declaration carries the comment
`init/deinit after every iteration of the do/while loop`.

`sane_exit` in the `dll` backend unloads the backend libraries it opened. A
backend whose own `sane_exit` does not release its `libusb` context therefore
leaves that context, and the two descriptors it owns, with the code that
could have freed them unloaded from the process - and the next `sane_init`
loads a fresh copy with fresh static state, which allocates another. That
accounts for the exact shape of the measurement: per backend, per reload,
never released, invisible to anything that only watches sockets.

If that is what is happening, the underlying fault is in `sane-backends`,
either an unbalanced `sanei_usb_init` count or the `dlclose` in `dll`. This
estate does not package `sane-backends`, and the one-line change on the
`AirSane` side removes the leak without needing it, so take that route even
though upstream is probably also at fault. Report it upstream either way.

### Confirm before changing anything

`printing_airsane_debug` exists now, and this is what it is for. `sanecpp`
logs the literal lines `sane_init(nullptr, nullptr)` and `sane_exit()` when
it makes those calls, and nothing reaches the journal without that variable
set, so one reload with it true settles whether the cycle happens per reload
and whether `sane_exit` really runs. Do that first: the whole theory above
rests on behaviour inferred from `/proc`.

### What the fix has to survive

- **`dll.conf` is read at `sane_init`.** Holding one initialisation for the
  process means a change to the enabled backend list needs a restart rather
  than a reload. `roles/printing` already notifies a restart when it edits
  that file, so nothing in this repository regresses, but say so in the
  patch.
- **A scanner plugged in later must still be found.** The reload exists to
  pick up `hotplug` events. Most backends enumerate again in
  `sane_get_devices`, which
  still runs per reload, but this needs testing with a `USB` scanner rather
  than reasoning: unplug it, reload, plug it in, reload, confirm it comes
  back.
- **The teardown `SEGV` is separate.** `airsaned` also crashes in
  `std::thread::join` on the way out, which is why the package stops it with
  `SIGKILL`. Fixing the leak removes the thing that triggers that crash most
  often; it does not fix the crash.

### How it would ship

`debian/source/format` in the `airsane` repository is `3.0 (quilt)` and there
are no patches yet, so this would be that repository's first - `debian/patches`
with a `series` file, a `DEP-3` header naming the upstream report, and the
`CI` workflow there publishing the rebuilt package to the registry. Then
`roles/printing` can drop `printing_airsane_limit_nofile` back to the
package's own value, and `printing_airsane_restart` stays on its own merits.

## Apply the LAN/tailnet name split to `acermagic`

`bobse16` and `homelab` were converged onto it on 2026-12-14; `acermagic` was
not, and still accepts the DNS configuration the control server pushes. On
that host a bare `homelab` therefore still means `100.64.0.3` rather than
`10.0.0.2`, which is the fault the split exists to fix - see
`roles/tailscale/defaults/main.yml` for what it cost on `bobse16`.

It was left out for a reason that has since gone away: `host_vars/acermagic.yml`
in the inventory repository held uncommitted work at the time, and editing a
file somebody is in the middle of is how that work gets committed by accident.
That work is now understood to be moot - see the section below.

What it needs, copied from `host_vars/bobse16.yml`:

- `tailscale_accept_dns: false`, plus `tailscale_resolver_servers` and
  `tailscale_resolver_domains`.
- `resolver_enabled` and the rest of the resolver block, which this host has
  never had. It is the only `LAN` host without one, so its search domain comes
  from the lease and is `lan` - the thing that has to stop being a search
  domain for the split to hold.
- `resolver_nm_connection` listing **every** profile it can come up on.
  `enp2s0` exists there and was down when last looked at, so the wireless
  profile is not necessarily the only one.

Converge `--tags tailscale` before `--tags resolver` the first time. In
`setup.yml` the resolver runs first, so on a host still set to accept the
pushed DNS its new address check fires before the fix is applied and fails.
The order stops mattering once the host is on the new setting.

## Decide what happens to the `tailnet` SMB work

Uncommitted on 2026-12-14, in the working tree rather than in any commit:

| repository          | path                                                          |
| ------------------- | ------------------------------------------------------------- |
| `bobbalisa_private` | `host_vars/acermagic.yml`, `host_vars/lisa-worktop.yml`       |
| `bobbalisa_public`  | `roles/windows/*`, `roles/fileserver/*`, `README.md` (staged) |

It gives `acermagic` an `SMB` listener on `tailscale0` so `lisa-worktop` can
write a monthly Windows system image to it by name. The decision on
2026-12-14 was that a laptop should not back up across the internet, which
makes the whole thing moot.

**It is not just moot, it widens exposure**, which is the reason to clear it
deliberately rather than let it sit: `fileserver_hosts_allow` gains
`100.64.0.0/10` and `fd7a:115c:a1e0::/48`, putting the file server's shares in
reach of every `tailnet` node - `racknerd` included, which is the
internet-facing host running the forge on 443. The file's own comment says as
much and accepts it; the thing being accepted no longer buys anything.

Nothing here has been reverted, because discarding somebody else's uncommitted
work is not a thing to do unasked. The choice is to revert it, or to commit it
to a branch and leave it parked.

It was **staged** in `bobbalisa_public` until 2026-12-14, when `pre-commit`
unstaged it: the hook stashes unstaged changes, and restoring the stash put
everything back in the working tree, the additions included - so
`roles/openbao/files/`, `roles/windows/tasks/image_backup.yml` and
`roles/windows/templates/` now read as untracked. No content was lost, and the
`git add` that staged them will need running again if it is kept.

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

## The `tailnet` resolver pin does not survive `netplan apply`

`tailscale-resolver.service` applies the `tailnet`'s domains to `tailscale0` with
`resolvectl`, which sets **runtime** state. Anything that reconfigures the link
drops it, and every `.lan` name then quietly resolves to a `LAN` address
instead of a `tailnet` one - no error, just the wrong answer.

`PartOf=tailscaled.service systemd-resolved.service NetworkManager.service`
covers a restart of any of those three, and that is most of it. It does **not**
cover `netplan apply`, which was observed twice on 2026-12-14 leaving
`tailscale0` with no domains at all and needing
`systemctl restart tailscale-resolver` by hand afterwards.

Options, none of them tried yet: a `networkd-dispatcher` hook, a `systemd.path`
unit watching the interface, or a periodic timer that reapplies and is cheap
enough to run often. The check that would catch it in the meantime already
exists - `resolver_verify_names` with `expect:` set fails loudly on exactly
this, which is how it was found both times.

## Give `bobse16` a public name, or decide it should not have one

`homelab.bobbalisa.org` and `acermagic.bobbalisa.org` resolve to the router's
`WAN` address from outside the house, through `CNAME`s in the `HE` zone.
`bobse16.bobbalisa.org` was added to the router on 2026-12-14 and answers
`10.0.0.8` from inside, but has no record at all from outside.

That is a real asymmetry and it may well be the right one - it is a laptop,
not a server, and nothing outside needs to reach it. The point of this entry is
that it should be a decision rather than an oversight, and that the `HE` zone
is edited outside this repository, so nothing here will converge it either way.
