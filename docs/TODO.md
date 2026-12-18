# TODO

Work that is planned, understood, and waiting on something this repository
cannot do by itself - a reboot, a hardware change, an upstream release.

## Done: the VPS resolves through its own upstream, proved by a cold boot

**`tailscale_accept_dns` is false on `racknerd`, and a reboot on 2026-12-18
proved the deadlock is closed.** `tailscaled` no longer writes that host's
`/etc/resolv.conf`, so it resolves through its own upstream whatever state the
`tailnet` is in.

The deadlock it closes: `tailscaled` rewrote `/etc/resolv.conf` to the
`tailnet` resolvers alone, `headscale` would not start until it resolved
`controlplane.tailscale.com` for a `DERP` map, and that name was answered only
by `MagicDNS`, served by `headscale`, on that host, which was not running.
After the 2026-12-15 reboot the client sat logged out reporting "fetch control
key: 502 Bad Gateway" and the restart counter reached 13.

**The cold boot is the evidence**, because a restart of the daemon is not the
same test:

| what                                    | before                         | after the reboot            |
| --------------------------------------- | ------------------------------ | --------------------------- |
| `headscale` on the first attempt        | counter reached 13             | `active`, `NRestarts=0`     |
| `/etc/resolv.conf`                      | `8.8.8.8`, hand-restored 12-15 | byte-identical digest       |
| `/etc/resolv.pre-tailscale-backup.conf` | held since September 2025      | gone, and did not come back |
| health warnings                         | a failed `resolvconf` call     | none                        |
| nodes back                              | -                              | all four live ones          |
| `vpn.bobbalisa.org/health`              | -                              | 200                         |

Removing that backup is what says `tailscaled` handed the file back. The
2026-12-15 recovery had copied it over `resolv.conf` by hand, which restored
resolution and left the client still owning the file, so the next
reconfiguration would have overwritten it again.

**The trade this item used to describe did not exist.** It read as a choice
between losing `MagicDNS` and configuring a static `DERP` map.
`systemd-resolved` is not in the query path on that host - `/etc/resolv.conf`
is a plain file from `SolusVM` that glibc reads directly, and `resolvectl`
reports `resolv.conf mode: foreign` - so the client runs `dns.directManager`
and "accept DNS" there could only ever have meant replacing the host's one
resolver. `tailscale_resolver_servers`, which gives the other three nodes the
`tailnet` names back, pins them through `resolvectl` and so decides nothing
there. It is left empty on purpose.

### The one name that did have to resolve, and the unseal it cost

The change went in claiming nothing on that host looks up a `.lan` name. That
was wrong. `/etc/profile.d/openbao.sh` exports
`BAO_ADDR=https://racknerd.lan.bobbalisa.org:8200`, so the first
`bao operator unseal` after the reboot failed with "no such host on
8.8.8.8:53" - with `OpenBao` sealed, which is where a reboot leaves a `Shamir`
seal. Reaching the `API` by address is no way round it either: the certificate
carries that name and no other subject.

`resolver_hosts_extra` answers it now, and answering it from the hosts file
rather than from `MagicDNS` is the right shape rather than a workaround.
Unsealing is a recovery operation, and `headscale` cannot serve a name to the
client trying to reach the thing that unseals the fleet while the host is
still coming up. That is the same circular dependency one layer down.

This also put that host's resolution in the inventory, where it had never
been - it was a provisioning template from the provider and nothing more.
`roles/resolver` now owns `/etc/hosts` there, holding the public name, the
short name and the `tailnet` one, and the role's own check holds all three to
their addresses. Proved to fail by naming a wrong address for the `tailnet`
one.

## Done: the failover teardown is tidied, and deleting the database was wrong

**Both loose ends are closed, and the first one would have been made worse by
the fix this item used to recommend.** Nothing fails over between the VPS and
the home server, and the hourly copy to the home server is still the whole
disaster plan -- which is now proved to work rather than assumed.

**Deleting the home server's leftover `library.db` would have replaced a stale
library with an empty one.** The app opens its database with no
`fileMustExist`, two lines after creating the directory:

```js
mkdirSync(dirname(DB_PATH), { recursive: true });
const db = new Database(DB_PATH);
```

`better-sqlite3` creates the file when it is absent, and `GENRE_SEED` is
imported in the same module, so a missing database does not produce an error
-- it produces a seeded, empty library that looks real. That is strictly worse
than the file it replaced, which was byte-identical to the live database.

**So the units are masked instead**, which costs no decision about data at all
and makes the dangerous action fail where it is taken:

```text
Failed to start home-library.socket: Unit home-library.socket is masked.
Failed to enable unit: Unit /etc/systemd/system/home-library.socket is masked
```

Five units are masked on the home server -- the socket, the service, the
`db-claim` and `vip` units, and the sync timer -- which together say that node
does not serve the library. Unmasking is one command on the day it should.
The database, its eight timestamped backups and its 218 covers are untouched.

**The laptop host's copy is gone, in the order that mattered.** The
forced-command line in `/root/.ssh/authorized_keys` went first, since a live
credential for a host that no longer receives anything is the part with teeth;
it was the only key in that file, so root `ssh` there now answers
`Permission denied (publickey)`, which is right on a host whose `sshd` says
`PermitRootLogin prohibit-password` and whose `Ansible` user is `ansible`.
Then the 19 MB of data, after checking it held nothing unique -- its
`library.db` was byte-identical to the home server's copy and its 218 covers
matched by name and size -- and then the account and group, which `userdel`
took together. `library_peer_enabled` is false in `host_vars` and the role now
skips with `changed=0`, so nothing recreates any of it.

**The copy itself was never broken, which took a measurement to establish.**
Its last transfer was 2026-12-16 and every hourly run since reported success,
which reads like a job that stopped doing anything. It is not: the sender
fingerprints the database, its `WAL` and the peer, and exits before doing work
when all three match, so a library nobody has edited transfers nothing and
leaves the copy's timestamp alone. Forcing one send proved the whole path --
the destination moved from 2026-12-16 08:43 to 2026-12-18 08:29 and the sender
logged `synced 970752 bytes + 218 cover file(s) to homelab.bobbalisa.org`.
Worth repeating that way, because the reassuring half of this is a `systemd`
unit reporting success for doing nothing.

One thing to know when reading these files: the snapshot the sender ships is a
`sqlite3 .backup` re-serialization, so its digest differs from the live
database's while holding the same rows. Comparing a standby copy against the
original by `sha256sum` says "different" on two files that agree. The digest
has also not changed since 2026-11-30, which is the real statement that nobody
has edited the library.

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

## Package a fixed `Go` and `golang.org/x/net`, then bake both into the `CI` image

Four repositories cannot publish until the estate has a `Go` newer than any
`Ubuntu` archive carries. `helm`, `oauth2-proxy`, `vale` and `forgejo` each
fail the pre-upload scan on eight `HIGH` findings, and the fix exists only
upstream.

Build and package both, and pre-install them into the runner image, so a job
compiles against a fixed `stdlib` without fetching anything mid-build.

### What is actually broken

The eight findings split in two, and only one half is a compiler problem:

- **Six are `stdlib`** - `CVE-2026-97044`, `97047`, `97048`, `97049`, `97050`
  and `97053` - fixed in `1.26.12` and `1.27.5`.
- **Two are `golang.org/x/net` `v0.63.0`**, fixed in `0.64.0`. No compiler
  change touches these: the version is a module requirement that upstream
  declares.

Both fixed versions were released upstream and neither has reached an archive.
`26.10` carries `1.27.1`, `24.04` carries `1.22` with a `1.26.8` backport.

### The builds already download a compiler, which is the opening

The scan reports `helm (gobinary)`, meaning it reads the build information
embedded in the finished binary rather than any manifest. It names `stdlib`
`1.27.4` on a job whose own archive `Go` is `1.22`, so the build is already
fetching a compiler that the container never installed - upstream's `go.mod`
asks for one and `Go` obliges.

So `GOTOOLCHAIN=go1.27.5` would clear the six `stdlib` findings today, by the
same mechanism that is fetching `1.27.4` now. That is the quick fix and not
the right one: every job would then pull a compiler over the public internet,
against a rule this estate already keeps everywhere else - `trivy` and its
database come from the instance's own registry precisely so a build does not
depend on `ghcr.io` or `github.com` being up.

### Do not patch `go.mod` to declare a version the build does not use

The scan reads the binary. Declaring a fixed version in `go.mod` while
compiling with the old one would turn the gate green and leave the binary
exactly as vulnerable, which is worse than a red build: it removes the signal
without removing the defect.

### Open questions

- Whether a newer compiler raises the minimum `golang.org/x` versions on its
  own, or whether each repository needs its own `golang.org/x/net` bump.
- Whether to ship the compiler as a package into the instance's registry, as
  everything else here is shipped, or to unpack it into the image directly.
  The first is consistent and slower to build; the second has nothing to
  check a checksum against later.
- Whether `1.26.12` is needed as well as `1.27.5`, which depends on whether
  any repository pins a `1.26` series compiler.

## Emit a `CycloneDX` `SBOM` from every repository and load it into `Dependency-Track`

Every packaging repository should publish a `CycloneDX` bill of materials
beside the package it builds, and a `Dependency-Track` instance should hold
them so that a new advisory names the affected packages without a rebuild.

The scan that gates publication already answers "is this package clean
today". An `SBOM` in a server answers the question that matters later: which
of the forty-seven packages contain the module an advisory landed against this
morning. That is the gap worth closing, and it is the part a reader should
see first.

### Emit it from the same target the scan already uses

`trivy fs --format cyclonedx --output sbom.json` is right for a source tree
and wrong for most of what this estate publishes. Two things force that:

- **A Go binary is the richest target there is**, and `trivy fs` over a
  directory holding one reports `not scanned`. `.forgejo/registry-upload`
  already knows this - it calls `rootfs` for compiled binaries and `fs` for
  source trees, and the `trivy_scan` helper takes the mode as its first
  argument. The `SBOM` has to follow the same split or it will describe the
  packaging rather than the package.
- **The binary carries what the build actually selected.** Today's work is
  the proof: `helm` declares `x/net` nowhere, resolved it to `v0.62.0`
  transitively, and only the scan of the built binary showed it. A source
  `SBOM` of that repository would list the `Debian` packaging files and miss
  every Go module in the shipped artifact.

So the change is one more call beside the existing `trivy_scan`, reusing the
mode that call already passes, rather than a line pasted into each workflow.

### Where the file goes is a decision, and committing it is the wrong one

`sbom.json` is generated, version-dependent and large. Committing it to each
repository would put a build artifact under review and guarantee merge
conflicts on every upstream bump. Two better options:

- Upload it to `Dependency-Track` from the same job that built it, and keep
  no file. Simplest, and the server becomes the only record.
- Attach it to the generic registry beside the package, as `trivy` itself is
  mirrored, and have the server pull from there. Slower to set up, and it
  survives the server being rebuilt.

### What standing up the server actually costs

- **It is a service with a database**, so it needs a host, a role, an `nginx`
  `vhost` and a certificate, like every other service here. `homelab` is the
  obvious host and is already the busiest.
- **Its default posture reaches the public internet.** `Dependency-Track`
  mirrors the `NVD` feed and queries `OSS Index` unless told otherwise, which
  is the same dependency on an outside service that the `trivy` mirror exists
  to avoid. Decide deliberately whether it mirrors, and from where.
- **Uploading needs an `API` key** with `BOM_UPLOAD`, which is another forge
  secret to create, scope and rotate - and the four forge tokens already
  waiting to move to `OpenBao` are the argument for doing that part first.

### Open questions for the `SBOM` work

- Whether one `Dependency-Track` project per repository is enough, or whether
  each target series needs its own, given one source tree can produce
  different module sets per series.
- Whether the non-Go repositories are worth including at first. A `Python` or
  shell package's `SBOM` is thin, and the value here is concentrated in the
  Go binaries that carry a hundred modules apiece.
- Whether `Dependency-Track` can read the mirrored `trivy` database, or
  whether running both means maintaining two vulnerability sources that will
  disagree.

## Rework the jobs page: ten changes, all of them settled

**Ten changes are wanted to the page now at `/running/`, and nothing is left to
decide.** It is not a `Forgejo` page: `nginx` serves `/var/lib/forgejo-jobs/`
from disk, so no forge template runs for it, and the whole thing is three
templates in `roles/forgejo` plus a snapshot script that rewrites `jobs.json`
from the database every 10 seconds. Most of the work lands in
`forgejo-jobs-index.html.j2`; the link targets need new columns in
`forgejo-jobs-snapshot.j2`.

**The columns, after the rename:** `STATUS`, `TASK`, `RUNNER`, `REPOSITORY`,
`WORKFLOW`, `STARTED`, `ELAPSED`. `JOB` goes, because the job name moves into
the `TASK` cell.

- **`TASK`** reads `{runner}#{task} ({job})` -- `homelab#3864 (mirror)` -- and
  links to the task, not to its run.
- **`RUNNER`** keeps its own column and links to
  `/admin/actions/runners/<id>`.
- **`REPOSITORY`** links to `/<owner>/<repo>`, which the page already builds as
  a cell and only needs repointing away from the run.
- **`WORKFLOW`** links to `/<owner>/<repo>/actions?workflow=<file>` and reads
  the file name trimmed: the cell says `mirror` while the query string takes
  `mirror.yml`.

**Linking a task is more specific than `Forgejo` manages itself**, which is
worth knowing before it looks like a mistake. There is no per-task route: the
forge's own runner details page prints a task id and sends you to the run --
`<a href="{{.GetRunLink}}">{{.ID}}</a>`, and `GetRunLink` returns
`task.Job.Run.Link()`. The most task-specific page that exists is the job's
attempt view, `/<owner>/<repo>/actions/runs/<index>/jobs/<job>/attempt/<n>`,
which is what shows that task's log. So the cell shows `action_task.id` and
links to the attempt view, and the number it shows is deliberately not the
number in the `URL`.

**Every link target is reproducible in `SQL`, including the awkward one.** The
snapshot already carries owner, repository, workflow and run index; it needs
`action_task.id`, `action_runner.id`, `action_run_job.attempt`, and the job's
index within its run. That last is a position rather than a stored column --
upstream finds it by searching `GetRunJobsByRunID`, whose own comment calls it
"kinda ugly that the `URL` uses the index rather than some other unique
identifier" -- but that function orders by `id`, so
`count(*) from action_run_job where run_id = ? and id < ?` reproduces it
exactly. Verified against task 3864: run index 403, job index 0, attempt 1,
runner `homelab`, job `mirror`, which rebuilds the example `URL` character for
character. **Two traps come with it:** `attempt` is coerced from 0 to 1 for the
`URL`, because a job no runner has fetched has no valid page, and the index is
derived, so if upstream ever drops that `OrderBy("id")` every link on the page
points at the wrong job without any error.

**`STARTED` is nearly free.** The snapshot already selects `arj.started`, and
the page already has an `iso()` helper that renders a timestamp to the second
in local time with an explicit offset, written that way deliberately: this
estate reads its logs in `EST`, and the comment on it says a bare `UTC`
timestamp beside `EST` journal entries is how an hour goes missing.

**No pager, and no items-per-page control.** The page shows exactly what
`jobs.json` holds -- at most `forgejo_jobs_page_limit` rows, 200 today, of jobs
unfinished or stopped within `forgejo_jobs_page_recent_seconds`, 1800 today.
That keeps the page a window on the last half hour rather than an archive, and
it keeps the snapshot the only thing that decides how much there is. Sorting by
a column header sorts that window.

**`/tasks/` is free, with one caveat worth knowing.** The live forge answers
404 there and no web route claims it; the only `/tasks` is under
`/api/v1/repos/.../actions/tasks`, which `nginx`'s own `/api/` block handles.
But `tasks` is **not** in `Forgejo`'s reserved usernames, so the `nginx` prefix
would shadow a user or organisation of that name -- the same exposure
`/running/` already has, and the reason the block carries a comment about
shadowing a path the forge might later claim.

**Making the menu look native is the open-ended one.** The navbar is a
hand-made copy: a `<nav class="top">` with its own inline `CSS` and nine links
listed in `forgejo_jobs_page_navlinks`, each checked once against the live
instance. Matching the real one means either serving the forge's own stylesheet
to a page `nginx` reads off disk, or copying its markup and keeping it in step
by hand. Both drift; the second drifts silently. Worth deciding which before
styling anything.

**One implementation note on sorting**: the table re-renders every 5 seconds,
half the snapshot interval, so the chosen column and direction have to live
outside `tick()` or every click is undone within five seconds.

What is left is small and has no open questions: the path and label for item 1,
the title, heading and empty-state text for item 10, and dropping the `JOB`
column for item 7.

## Give the router a post-quantum host key, probably by forking `dropbear`

**The router's key exchange is already post-quantum; its host key is not.**
Measured 2026-12-18 against `dropbear` v2026.94, which is what the device runs:

```text
debug2: KEX algorithms: sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com,
  curve25519-sha256,curve25519-sha256@libssh.org,diffie-hellman-group14-sha256,...
debug2: host key algorithms: ssh-ed25519,ecdsa-sha2-nistp256,rsa-sha2-256
debug1: kex: algorithm: sntrup761x25519-sha512
```

So a session to this device is already safe against harvest-now-decrypt-later:
the hybrid `sntrup761` exchange is offered first and is what gets negotiated,
with no configuration on either side. **What is left is authentication**, and
splitting those two is the whole of this item -- "enable post-quantum
encryption" is done, and the work that remains is post-quantum signatures.

**The client half is ready and waiting.** `openssh-client`
`1:10.6p2-1ubuntu1~ppa1` from the registry offers `ssh-mldsa44-ed25519` and its
certificate form, the same algorithm the forge authenticates with, so the only
side that cannot speak it is the router.

**Nothing can be installed to fix this**, which is why forking is the likely
answer rather than a fallback. This target's feed
(`snapshots/targets/airoha/an7581`) carries no `openssh` package at all, so
replacing `dropbear` with `OpenSSH` means building it for
`aarch64_cortex-a53`, not installing it. Space is not the obstacle either way:
`/overlay` has 336 MB free of 352 MB.

Three routes, in rough order of how much they cost:

- **Patch `dropbear`.** It already carries `sntrup761`, so the primitive and
  the hybrid-construction plumbing are there; what is missing is an `ML-DSA`
  signature type and its host-key handling. Smallest codebase of the three and
  the one that keeps the device's existing init, config and footprint. It is
  also a fork of a security-critical daemon on the host that is the LAN's only
  route out, which is the real cost.
- **Build `OpenSSH` for `OpenWrt`.** The patch is already carried for `amd64`,
  so this is a cross-build rather than new work, but it swaps the whole `SSH`
  server on the router for one nothing else on the device expects.
- **Leave it.** Worth stating plainly: a forged router host key needs a
  quantum adversary that does not exist yet and a position on the path, and
  the keys rotate. The exposure is impersonation of this one host in future,
  not any recorded session, because the exchange is already hybrid.

Whichever is chosen, the test is the client's own output: a connection whose
`host key algorithm` line reads `ssh-mldsa44-ed25519` rather than
`ssh-ed25519`. Confirm the `KEX` line still says `sntrup761x25519-sha512`
afterwards, since a hand-built daemon is the easy way to lose what is working
today.

## Changing one `uci` list reloads the radio and drops every station

**Every `uci` task in `roles/openwrt_router` notifies all four reload handlers,
so editing a `dnsmasq` list reloads the wireless.** Measured 2026-12-18, adding
one name to `dhcp.@dnsmasq[0].address`: the run reported `changed=5` -- the one
list task and all four handlers -- and the router's log shows a station leaving
as it happened.

```text
Fri Dec 18 13:05:42 2026 daemon.info hostapd: phy0.0-ap0:
  STA aa:61:71:ba:c9:46 IEEE 802.11: disassociated
```

That is 08:05:42 local, the moment of the apply. The device logs in `UTC`
while the rest of the estate is `EST`, which is worth knowing before reading
any timestamp off it.

**The role already says this is the expensive one.** The handler file's own
header calls `wifi reload` "the most disruptive - every station
re-associates", and notes it cannot fix the fault this radio actually hits,
where only a reboot clears a wedged station table. The reload costs everyone's
Wi-Fi and, in that case, changes nothing.

**It is deliberate rather than overlooked**, which is why this is a decision
and not a bug to fix quietly. `vars/main.yml` explains the choice: a single
`operations` list can touch `network`, `firewall` and `dhcp` at once, and
inferring the service from the key space is what the retired `apply-config.sh`
did with `awk`. The handler header's "each one guarded" is true only in the
weak sense -- the handlers fire when some `uci` task changed, not when the
service they restart was the one that changed.

**The cheap version of the inference is already in hand.** Each `uci` task
builds its operations from the key space it was given, so it knows which
packages it touched without any parsing: `dhcp.` to `dnsmasq`, `network.` to
`network`, `firewall.` to `firewall`, `wireless.` to `wifi`. That is not the
`awk` over a shell script that was rejected; it is the data the task already
holds. The reason to think before writing it is that a missed mapping leaves a
change committed to `/etc/config` and not running, which is a quieter fault
than a Wi-Fi blip and much harder to see.

## Done: the firewall came up without a public rule, and the forge left the internet

**The forge, both package registries and the library were unreachable from
the internet for two days, and the cause was one missing `ufw` rule.**
`bootstrap_ufw_manage` went true for `homelab` in `e74eec6`, written 2026-12-14
and applied there 2026-12-16 at 14:00:56. `bootstrap_ufw_rules` scoped 443 to
`10.0.0.0/24` and `172.16.0.0/12`; a public entry was never written. The last
request from a public address reached `nginx` at 13:59:09, 107 seconds before
the firewall came up. 9596 public requests were served on the last whole day
before it and none on either day after.

Fixed 2026-12-18 by adding public rules for 80 and 443. The forge answers
`/api/v1/version` from the VPS in 0.305 s, `apt-get update` fetches the
registry again, and `golangci-lint 2.16.0-1` has a candidate there.

### Why every measurement pointed somewhere else

Nothing logged a refusal. The policy is drop, so every connection from outside
died in silence, and the one port that stayed open made the house look
reachable.

| what was measured               | what it showed                     | why it misled                                           |
| ------------------------------- | ---------------------------------- | ------------------------------------------------------- |
| the name resolves               | `73.120.144.46`, correct           | ruled out `DNS`, which was right                        |
| that is the live `WAN` address  | `ubus` agrees, no `DDNS` lag       | ruled out the address, also right                       |
| 443 is forwarded                | `DNAT` to `10.0.0.2` in the config | the forward was never the problem                       |
| the route is ordinary           | `via 96.44.137.1`, no policy rule  | the route was never the problem                         |
| the `tarpit` is not blocking it | absent from `blocked4`/`blocked6`  | true, and the wrong firewall                            |
| 65432 answers from outside      | open throughout                    | **it forwards to `acermagic`, where `ufw` is inactive** |

That last row is the whole trap. One port answering and the rest timing out
reads as a per-port filter somewhere in the path, which is why the hosting
side and the home `ISP` were suspected and a second external vantage point
looked necessary. It was never needed: the two ports land on different hosts.

### What settled it

`tcpdump` on `homelab`'s `enp6s0`, with a connection fired from the VPS at the
same time. The `SYN` arrives, correctly translated to `10.0.0.2:443`, and is
answered with nothing - seven retries - while the same capture carries this
host's own live outbound connection to the VPS. Everything upstream works and
the destination is dropping. `ufw status` then shows 443 allowed from the
`LAN` and the container bridges and nowhere else, beside a `65432/tcp ALLOW IN
Anywhere` that explains the asymmetry on sight.

### What else it had already cost

`acc3f2d`, "let the CI containers on `homelab` reach the forge over HTTPS", was
this same wall seen from inside the house: every job cloning over HTTPS died
on a 135-second timeout, it was read as the container bridge being unable to
reach the host, and `trivy` was baked into the CI image to avoid fetching it.
The bridge was never the problem. The `golangci-lint` entry in
`sources_skip_packages` on the VPS was the other one; it stays, because nothing there
wants a Go linter, but it is a preference now rather than a workaround.

### The narrow rules are kept on purpose

`tasks/ufw.yml` only ever adds, so a rule dropped from the list stays on the
host regardless. More to the point, if the public entry is ever removed
deliberately, the `LAN` and the CI containers should keep working rather than
break as collateral.

### One check-mode bug found on the way

`roles/bootstrap/tasks/ufw.yml` read the firewall's state with
`ansible.builtin.command` and no `check_mode: false`, so `--check` skipped both
reads and returned empty output. The guard that refuses to close the door on
the `ssh` port then searched an empty string and failed every time, which made
the file impossible to check-run on any host. The status read failed the other
way and quietly: an empty string does not contain `inactive`, so a check
against a host whose firewall is off reported no intention to turn it on.

## Done: the three things found while adding runner preference

**All three are closed as of 2026-12-18.** What is kept here is the part worth
not rediscovering.

**`sccache` fails closed, and the knob that looks like the fix is not one.**
With its store pointed at a dead address, `sccache gcc -c t.c` exits 2 and
writes no object file; `SCCACHE_IGNORE_SERVER_IO_ERROR=1` changes nothing,
because it concerns the client's socket to its own daemon rather than the
store. The same compile through `/usr/lib/ccache/gcc` exits 0 and produces an
object, and a `cgo` build with the store dead succeeds with the launcher and
produces no binary at all with `sccache` in `CC`. So `CC` and `CXX` now name
the launcher `ccache` installs, which also fixes the thing that made setting them a trade:
one path rather than a command with an argument is what `cmake` accepts --
configure fails with the old value and succeeds with the new one. The split is
one tool per language now, `ccache` for C and C++, `sccache` for `rustc`.

**A runner order cannot be checked from the binary, so the role reads the
schema.** `roles/forgejo` asserts on every converge that
`forgejo_migration` holds `v17z_add-action-runner-sort-order` and that
`action_runner` has `sort_order`, after a `flush_handlers` so the migration has
run. Both halves, because they can disagree. The case it exists for is quiet:
a build that lost the migration file still reports the same version and still
carries every string the dispatch code does, and on a database that has not
migrated it starts cleanly, accepts an order on the page and ignores it.
On a database that HAS migrated the same build at least fails loudly, since
`forgejo_migrations.Migrate` refuses to start against a migration the binary
does not register -- which is also why going back to a stock `Forgejo` needs
that row deleted first.

**`/usr/local/bin` on the VPS is three role-written scripts and nothing else.**
`eksctl` is gone, 146 MB from 2026-08-14 that no unit, cron, `profile.d` entry
or file under `/root` referenced. The `openbao-generate-root-token~` editor
backup went with it. So did `__pycache__`, and that one had a cause rather than
a history: `roles/mail` checked the `dmarc-summary` template with
`python3 -m py_compile`, which wrote root-owned bytecode into a directory of
executables on every converge, for a file that is run as a script and never
imported. The check now compiles in memory, which raises the same
`SyntaxError` and writes nothing.
