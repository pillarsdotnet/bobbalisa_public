# TODO

Work that is planned, understood, and waiting on something this repository
cannot do by itself - a reboot, a hardware change, an upstream release. A
section headed `Done` is finished; one headed `Closed` was dropped on purpose,
with the reason kept so it is not reopened by accident.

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

## Closed: one `WebAuthn` credential is enough, root on the host being the recovery path

Dropped on 2026-12-18 by decision rather than finished, and recorded here so
it is not raised again.

**The credential that mattered is enrolled.** `TOTP` went on 2026-12-10 and a
`1Password` passkey on 2026-12-18, exercised the same day through a sign-out
and a sign-in. That closes the phishing gap: a `TOTP` code can be asked for by
a convincing page and relayed to the real one inside its thirty-second window,
while a `WebAuthn` credential is bound to the origin that created it and signs
nothing for a page that only looks right. The `HashiCorp` compromise of
2026-12-05 ran entirely on valid credentials, which is why that gap was worth
shutting.

**What remained was a second credential, and its only argument was lockout.**
This item treated a shell on the forge host as the bad outcome - the thing a
spare authenticator exists to avoid. It is not: root on that host is ordinary
access here, and the database can be edited directly from it. So losing the
one authenticator costs an inconvenience, not the account, and a second
credential buys redundancy against something already redundant.

## Replace the forge's tokens with rules, and keep `OpenBao` for the one that must be a secret

**`MIRROR_TOKEN` expires 2027-03-10, and all 28 mirrors stop pushing that
day.** That date is the clock on this item and nothing below moves it; a
credential expires where it was issued, not where its bytes are stored.

The plan settled on 2026-12-18 is two tracks, because the two remaining
secrets are not the same kind of thing:

| secret           | what it authenticates to | replacement                              | secret left |
| ---------------- | ------------------------ | ---------------------------------------- | ----------- |
| `REGISTRY_TOKEN` | this forge's own `API`   | an authorized integration                | none        |
| `MIRROR_TOKEN`   | `GitHub`                 | `OpenBao`, read with the `Actions` `JWT` | one         |

### The forge's own token does not need to exist

**This fork ships authorized integrations, and the deployed binary has them.**
`forgejo admin user create-authorized-integration` is present in
`17.0.2+gitea-1.22.0.mldsa-pq3`, checked on `homelab` rather than in the
checkout. `Forgejo` accepts a `JWT`, tests its claims against stored rules, and
grants `API` access as the named user - scoped by `--scope` and confined by
`--repo` to named repositories. A workflow carrying `enable-openid-connect:
true` presents the `Actions` token it already gets and needs no secret at all.

That retires `REGISTRY_TOKEN` outright: one rule replaces 39 per-repository
secret placements, with nothing to rotate, nothing to expire and nothing to
leak. Rules come in four shapes - `--claim-eq`, `--claim-in`, `--claim-glob`
and `--claim-glob-in`.

**The issuer is a `URN`, not a `URL`**:
`urn:forgejo:authorized-integrations:actions`. An internal issuer verifies a
signature the instance itself produced, so there is no discovery fetch, no
requirement that the forge answer over `TLS` to itself, and no stored record
that breaks when `AppURL` changes. None of the `[authorized_integration]`
network settings - `ALLOWED_DOMAINS`, `BLOCKED_DOMAINS`,
`ALLOW_LOCALNETWORKS` - apply to this case; they gate fetching an outside
issuer's keys.

Claims available to a rule, from `IDTokenCustomClaims`: `actor`, `actor_id`,
`base_ref`, `event_name`, `head_ref`, `ref`, `ref_protected`, `ref_type`,
`repository`, `repository_id`, `repository_owner`, `repository_owner_id`,
`run_attempt`, `run_id`, `run_number`, `sha`, `workflow` and `workflow_ref`,
plus `sub`, `aud` and `iss`.

**`sub` has two formats and this instance uses one of them, which was
measured rather than reasoned about.** A probe run on 2026-12-18 returned

```text
sub  repo:pillarsdotnet-1/bobbalisa_public-6:ref:refs/heads/oidc-probe
iss  https://forgejo.bobbalisa.org/api/actions
aud  https://forgejo.bobbalisa.org/pillarsdotnet
alg  RS256, with a kid
```

so the format in use is the current one, `owner-ownerid/repo-repoid`, whose
point is that renaming or deleting an owner cannot hand its trust to whoever
takes the name next. The database agrees for the whole estate: all 56 rows in
`repo_unit` of the `Actions` type carry no `OIDCSubjectFormat`, which means
the default, and **not one is on `legacy-forgejo-v15`** - even though
migration `v16a_add_oidcsubjectformat_actions_unit_config` exists to put
repositories that already had `Actions` enabled onto exactly that. Reading the
migration and expecting the legacy format was wrong, and one probe settled it.

One glob therefore covers the estate. Keep reading the claim rather than the
documentation anyway, because the format is stored per repository and nothing
stops a later one differing.

The `aud` claim defaults to `AppURL` plus the repository owner and a workflow
can ask for another: the same probe requested `?audience=openbao` and got
`"aud": "openbao"`, which is what lets one token be aimed at `OpenBao` and
another at the forge.

### Proved end to end on 2026-12-18

A throwaway integration, `read:repository` over this repository alone, with
one rule - `sub` matching `repo:pillarsdotnet-1/bobbalisa_public-6:ref:*`. A
job carrying `enable-openid-connect: true` asked for that integration's
audience, presented the token as `Authorization: Bearer`, and got

| call                                   | result                                  |
| -------------------------------------- | --------------------------------------- |
| `repos/pillarsdotnet/bobbalisa_public` | **200**, with no stored secret anywhere |
| `user`                                 | **403**, the scope refuses it           |
| `repos/pillarsdotnet/forgejo`          | **404**, the repository list refuses it |

Both confinements bite, and the 403 and the 404 are different mechanisms: one
is the scope, one is the resource list, and a rule needs both to be narrow.

**The audience has to be asked for.** Creating the integration minted
`u:1:<uuid>` as its own audience, and the default `aud` - `AppURL` plus the
owner - does not match it, so the workflow appends `&audience=` with that
value or authentication fails. It is not a secret: it selects which
integration to match, like a client id, and the signature and the rules are
what authorize. It is one more string a workflow has to carry.

**Creating one is scripted; removing one is not.**
`create-authorized-integration` is the only subcommand there is - no list, no
delete - so an integration is retired through Settings then Applications by
hand, the same asymmetry as an access token and worth knowing before making
one. The throwaway above is still live and needs that click.

### A package integration cannot have a repository list, and that settles it

There was a question here about whether one integration should cover every
package or one should be minted per package, and whether adding a repository
later would mean revoking and replacing. The forge answered both on
2026-12-18 by refusing the command:

```text
Command error: specified repository access token: invalid scope:
               cannot be combined with scope write:package
```

Measured for `read:package` and `write:package` alike, and `write:repository`
with the same list was accepted in the same breath, so this is specific to the
package scopes rather than a malformed invocation. Package endpoints are
`/api/packages/{owner}/...` and never reach a repository, so the reducer that
narrows access per repository has nothing to narrow - and rather than ignore
the list silently, the forge refuses it.

**So there is exactly one shape available**: one integration, `write:package`
and nothing else, over all repositories, with the claim rule as the only
control. That rule is what makes "present and future" work without touching
anything:

```text
--claim-glob 'sub=repo:pillarsdotnet-1/*:ref:refs/heads/main'
```

The owner id is immutable, so a renamed or re-created owner cannot inherit the
trust, and a repository added next year matches the day it is created. No
list to edit, so nothing to forget to edit.

**And an integration is editable after creation anyway.**
`/user/settings/authorized-integrations/{id}/edit` updates the issuer, the
claim rules, the scope and the repository list, the last of them replaced
wholesale by `UpdateAuthorizedIntegrationResourceRepos`. Revoking and
replacing to change a list was never necessary; for a package integration
there is no list to change.

What is left is narrowing the rule beyond the owner, if that is wanted: a ref
clause stops a pull request branch publishing, and a `workflow_ref` clause
stops any workflow but the publishing one from asking at all.

### The package grant exists and is proved

`actions-package-publish` was created on 2026-12-18: scope `write:package`
and nothing else, all repositories because the forge allows no other shape,
and one rule -

```text
sub glob-in [ repo:pillarsdotnet-1/*:ref:refs/heads/main,
              repo:pillarsdotnet-1/*:ref:refs/heads/debian/latest ]
```

Those are the only two branches that publish, counted across the 39
repositories that hold the `REGISTRY_TOKEN` secret: 27 on `main`, 13 on
`debian/latest`, and no workflow triggered by a tag. A repository added later
matches the day it is created, and the owner id is immutable, so a re-created
owner cannot inherit the grant.

Proved by re-uploading a generic file that already exists, so a success ends
in 409 and nothing is created:

| ref                     | `Bearer` | `Basic` |
| ----------------------- | -------- | ------- |
| `refs/heads/main`       | **409**  | **409** |
| `refs/heads/oidc-probe` | **401**  | **401** |

409 is authentication succeeding and `write:package` being granted; 401 is
the branch clause refusing a ref it does not list. Both transports work,
which matters more than it looks: `build-check` publishes with
`curl -u "$REGISTRY_USER:$REGISTRY_TOKEN"`, and the integration accepts
`Basic`, so **the upload script needs no change at all**. Only where the
value comes from changes.

### The rollout is done; the secret can go once the runs are green

76 files across 40 repositories, 2026-12-18. Every publishing workflow gained
`enable-openid-connect: true` on its job and lost
`REGISTRY_TOKEN: ${{ secrets.REGISTRY_TOKEN }}`; every upload script gained a
`registry_token` function and now spends `$(registry_token)` where it spent
`$REGISTRY_TOKEN`.

**The function is called at the point of use, and that is the whole design.**
An id token lives one hour. The upload happens after the build and every
check in front of it, and the `nodejs` package has taken **2h56m** to reach
that line - `uv-debian` peaks at 46 minutes. A token fetched at the top of a
job would have worked for most packages and expired for the slowest, which is
the worst way for a credential to fail. Minting per upload costs one fast call
to the forge. `REGISTRY_TOKEN` still wins when set, so running a script by
hand with a personal token is unchanged.

Proved on `uv-debian` before the sweep: both matrix legs green, and
`already present: uv_0.13.13-3_amd64.deb` on `resolute` and on `stonking` -
a 409, so the credential was accepted, `write:package` was granted, and
nothing was republished.

Five repositories were deliberately left alone: `anki-debian`,
`apt-xapian-index`, `epub-shrink`, `forgejo-runner-debian` and
`python-mashumaro` carry an upload script, but no workflow of theirs wires
the secret, so there is nothing there to convert yet.

### What the sweep broke, and how it showed up

**Removing the secret where it was a step's only `env` key left `env:` with
nothing under it.** The forge's own schema check refuses that outright - _Line:
40 Column 19: Expected a mapping got scalar_, then _the workflow file is not
usable_ - so the job never started. It hit **20 of the 40**, `nodejs` among
them. A `yaml.safe_load` of every converted workflow finds it in one pass, and
that pass is now the check to run before pushing a sweep, not after.

**Three repositories publish from a script the sweep never looked at**, so
they lost their credential outright: `deb-mirror`'s `mirror.py`, and the
`mirror-shellcheck` and `mirror-trivy` scripts. The sweep keyed on
`build-check` and `registry-upload` by name. The lesson is to key on the
_consumer_ - anything mentioning the variable - and not on a filename.

**`mirror.py` asks for a token only after `if not behind: return`.** A night
with every mirror up to date never touches the credential, so a broken mint
would have stayed invisible until upstream next released. It now mints and
discards under Actions, which is why that run prints `credential: minted from
this job's identity`.

**Every comment that said a secret was needed said so falsely**, 39 of them.
Rewritten. The account of the sixty-six shadowing repository secrets is kept,
because a credential minted per run is precisely what stops that recurring.

### `homelab` restarted at 17:21 and took the queue with it

Boot `87b8a9a9` ended 2026-12-18 17:21:01 and boot `de766a01` began 17:22:08.
Jobs in flight died with the host: `curl: (7) Failed to connect to
forgejo.bobbalisa.org port 443` in six of them at the same second, and eight
more - all started 17:20:34 to 17:20:40 - were reaped as failed at 17:32,
about eleven minutes later. **the forge reaps such a task rather than queueing it
again**, so those nine repositories had the converted code on `main` and no run
behind it, and nothing queued to give them one. They were re-triggered by
hand.

Two failures that look alike are not: `jujutsu-debian` and `yq-go-debian`
both died on `curl: (28) Connection timed out after 300…ms` fetching
documentation from upstream, which has nothing to do with any of this.

**`OpenBao` auto-unsealed on that reboot, first attempt, `NRestarts=0`,
`post-unseal setup complete` at 17:22:26.** The retry drop-in had only been
proved on throwaway transient units until now; this was a real boot. It
listens on `100.64.0.3:8200`, the `tailnet` address, so a probe against
`127.0.0.1:8200` is refused and means nothing.

### Where it stands

Proved end to end, reading the run log rather than the job's colour:
`uv-debian`, `vips`, `libuv1`, `golangci-lint-debian`, `lazyjira-debian`,
`jujutsu-debian`, `PSScriptAnalyzer` all report `already present` on an
upload - a 409, so the minted credential was accepted and `write:package`
granted - and `deb-mirror` reports its minted credential.

**23 of the 40 have a green publishing run; 17 have not published at all.**
Counting green _runs_ overstates it, and I did overstate it once: a repository
whose only green job is `lint` has proved nothing about publishing. Every one
of the 17 carries `paths-ignore: ".forgejo/**"`, which is right - a change to
CI must not republish a package - so a conversion that touches only
`.forgejo/` cannot ask for the run that would prove it. All 17 accept
`workflow_dispatch`.

What _is_ proved for all 40 by reading the files rather than the runs: every
job that invokes an upload script carries `enable-openid-connect: true` (40
of 40), no workflow that uploads was left unconverted, and no workflow has an
empty `env:` or fails to parse.

**`REGISTRY_TOKEN` is still owner-wide and must not be deleted until those 17
have published.** Until then it is the only thing holding up a repository
whose conversion is wrong. The two shell mirrors are covered by textual
identity with a function proved elsewhere, not by a run of their own: neither
uploads anything while upstream is quiet.

### Asking for the runs: `scripts/trigger-unexercised.py`

The script finds the 40 publishers in the local checkouts, reads the log of
each one's newest successful post-conversion run, and dispatches every
repository whose log holds no line from the upload loop. It reads logs rather
than job colours on purpose, and `--watch` reads them again afterwards, because
the failure worth catching is a dispatch that goes green having published
nothing. It wants a token in `FORGE_TOKEN`, refuses to write anything until
`GET /user` names the owner, and `--dry-run` reports without dispatching.

It also settles the five repositories the rollout skipped, from evidence rather
than from memory: `anki-debian`, `apt-xapian-index`, `epub-shrink` and
`forgejo-runner-debian` run `build-check` without setting `REGISTRY_SERIES`, so
they build a package and publish nothing and need no credential at all, and
`python-mashumaro` holds a `registry-upload` that no workflow of its own runs.

**A dispatch alone will not prove seven of them.** `airsane`, `gimp-deb`,
`sane-backends`, `python-ajsonrpc`, `filter-rspamd-debian`,
`shellcheck-mirror` and `trivy-mirror` ask the registry what is published
before they build and exit 0 when the version is already there - which is
right, and costs seconds instead of an hour - but it means a re-run of an
unchanged commit never reaches `registry_token` and goes green having proved
nothing. `mirror.py` has the answer already: print the minted credential's
arrival on the way out. Those seven want the same four lines before their
dispatch means anything.

### `OpenBao` is for the credential this forge cannot mint

`GitHub` does not trust a `JWT` this forge signed, so the mirror credential
stays a secret somebody holds. `OpenBao` is the right holder - its `jwt` auth
method verifies the same `Actions` token, which solves secret zero: a workflow
authenticates with a token it is handed and reads the mirror credential, with
no bootstrap secret anywhere. What that buys is the end of 28 per-repository
placements and of `~/MIRROR_TOKEN` sitting on a host.

**What it does not buy is the date.** Removing 2027-03-10 means replacing the
fine-grained token with a `GitHub` App, whose installation tokens are minted
hourly and scoped per repository; `OpenBao` would then hold the App's private
key. `OpenBao` ships no `GitHub` secrets engine, so the minting is either a
community plugin or a few lines in the workflow. Decide that before renewing
by hand, because renewing by hand is the thing being replaced.

### First: `OpenBao` has to survive a reboot, and today it did not

**`homelab`'s `OpenBao` was `failed` for 24 hours**, found 2026-12-18. It had
been down since 15:37 the previous day, because at boot it configures its
transit seal against `racknerd` and

```text
Error configuring seal "transit": Put "https://racknerd.lan.bobbalisa.org:8200/
v1/transit/encrypt/unseal-homelab": dial tcp: lookup
racknerd.lan.bobbalisa.org on 127.0.0.53:53: server misbehaving
```

Three attempts in 38 seconds exhausted the start limit, and `start-limit-hit`
is terminal - nothing retries afterwards. Starting it by hand on 2026-12-18
worked first time and it unsealed through transit without a share, which
confirms the seal relationship is sound.

**The host had no network, and `network-online.target` was not lying.** The
`ethernet` cable was not plugged in when that boot happened. `enp6s0` went to
`unavailable` at 15:36:30.363 for want of a carrier, `NetworkManager` waited
its default `carrier-wait-timeout` of 6000 ms, gave up, and `nm-online`
returned at 15:36:36.378 - fifteen milliseconds later. Wireless associated at
15:37:32, 56 seconds after that. So the target meant what it says, which is
"`NetworkManager` has stopped trying", and the first diagnosis here - that it
fires before an address exists - was wrong.

Raising `carrier-wait-timeout` would have added that delay to the boot and
still produced no address, there being no cable to find; `ipv4.may-fail no`
would have been worse, blocking on a connection that could not activate. **The
defect was never in the network layer. It was a service treating a transient
absence as permanent**, and that is what the unit change fixes: retrying every
15 seconds without limit, it would have come up on its fourth attempt when
wireless arrived rather than being declared dead on its third.

The lesson generalises past this one unit. A host here can reach the network a
minute after it reaches `network-online.target`, for reasons as ordinary as a
cable, so anything that must survive a reboot unattended needs a retry that
outlasts a human walking to the switch - not a tighter ordering dependency.

### Revocation is still a job for a person

`forgejo admin user generate-access-token` runs on the host as the service
account, so minting needs neither the account password nor a live `TOTP` code.
**Revocation has no such path.** `DELETE /api/v1/users/{username}/tokens/{id}`
answers 401 to a token however that token is scoped, by name or by numeric id
alike, and no `admin` subcommand deletes one. Measured 2026-12-10, after a
rotation left ten tokens behind that the forge could create and could not
remove.

These four stay until the replacements above are confirmed working, at which
point they are retired by hand through Settings then Applications:

| token                      | scope                                             | last used  | action                                   |
| -------------------------- | ------------------------------------------------- | ---------- | ---------------------------------------- |
| `all-access`               | `all`                                             | 2026-12-05 | find out what still uses it, then revoke |
| `estate-privacy-work`      | `write:package`, `write:repository`               | 2026-12-04 | revoke                                   |
| `estate-privacy-work-full` | `write:package`, `write:repository`, `write:user` | 2026-12-04 | revoke                                   |
| `apt-fleet-package-read`   | `read:package`                                    | daily      | leave; already minimal                   |

None of the four expires, and one carries `write:user` - the scope that lets a
leaked token mint more tokens.

### The 2026-12-10 scoping is gone, and the rotation took it

**Every `Actions` secret on this instance is owner-wide right now.** Read out
of the database on 2026-12-18, which is the only place that answers this
honestly:

| secret           | `owner_id` | `repo_id` | created                 |
| ---------------- | ---------- | --------- | ----------------------- |
| `MIRROR_TOKEN`   | 1          | 0         | 2026-12-14 13:11:56 EST |
| `REGISTRY_TOKEN` | 1          | 0         | 2026-12-14 13:12:15 EST |
| `REPO_READ`      | 1          | 0         | 2026-12-16 22:42:31 EST |

`repo_id = 0` is what owner-wide means, and there are **no rows with a
`repo_id` at all** - not one of the 39 and 28 per-repository placements
survives. Those were made on 2026-12-10 and these rows were written on
2026-12-14, four days later, which dates the loss to the token rotation: the
replacement value went back in the way the web interface makes easy, at owner
level, and the per-repository copies went away with the value they held.

So **any workflow in any of this account's repositories can read all three**,
which is the state the 2026-12-10 work existed to end. `REPO_READ` is a third
secret this item had never recorded.

That is an argument for the two tracks above rather than for doing 2026-12-10
again. A placement is undone by the next person in a hurry; a claim rule is
not a thing you can accidentally paste into the wrong scope, and the track
that removes the secret entirely cannot regress at all.

Scopes cannot be narrowed after a token is created, so every change here is
"create the replacement, place it, revoke the original".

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

If a renewal is still needed before the App decision lands, it is the same work
as the first time: create the token over those 28 with `Contents` and
`Workflows` write and nothing else, write it to `~/MIRROR_TOKEN` on the host
that runs the script, then

```sh
MIRROR_TOKEN_VALUE=$(tr -d '\r\n' < ~/MIRROR_TOKEN) \
  ./scripts/scope-action-secrets.py --secret MIRROR_TOKEN --apply --verify
```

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

## Done: the fixed `Go` and `x/net` shipped, and this item had gone stale

**All of it was already built; nothing was outstanding when this was checked
on 2026-12-18.** The item described work that had since been done in the
packaging repositories and never struck from here.

| what it asked for                | what is actually there                                                         |
| -------------------------------- | ------------------------------------------------------------------------------ |
| package a fixed `Go`             | `golang-toolchain-debian` builds `golang-1.27` `1.27.5-1`                      |
| get it off the public internet   | fetched as the `golang.org/toolchain` module, checked against `sum.golang.org` |
| put it in the registry           | candidate `1.27.5-1` from the instance's own `Debian` registry                 |
| bake it into the `CI` image      | the image copies the `.deb` in and installs it, for 26.04 and 26.10            |
| fix the two `x/net` findings     | rebuilt against `x/net` `0.65.0`, not the `0.64.0` guessed here                |
| the four repositories publishing | `helm`, `vale`, `oauth2-proxy` and `forgejo` all carry `-2` rebuild revisions  |

### The open questions, answered

- **Does a newer compiler raise the `golang.org/x` versions by itself?** No. A
  module's selected version comes from its own `go.mod`, so each repository
  needed its own bump, and each got one.
- **Package it or unpack it into the image?** Packaged, which is what the
  "nothing to check a checksum against" objection pointed at. The image copies
  a `.deb` whose `sha256` `Ansible` checks before the build, and it is not a
  pin: a job still runs `apt-get build-dep`, so a later release is taken
  without waiting for an image rebuild.
- **Is `1.26.12` needed as well?** No. Nothing pins a `1.26` series compiler.

### One thing worth not re-learning

Every one of these repositories greps as though it pinned `GOTOOLCHAIN=go1.27.4`,
the exact version the six advisories were published against. **Those are
comments recording the move away from it.** The live setting is
`export GOTOOLCHAIN := local`, so a build uses the installed packaged compiler
and downloads nothing. Read `debian/rules` before believing a `grep`.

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

## Done: the tasks page wears the forge's stylesheet and fetches its menu

**Nothing about the page's appearance is copied any more.** Done 2026-12-18,
which closes the last of the ten changes. The stylesheet links are read off
the running instance at converge time; the navbar is fetched by the browser
at load, with the viewer's own cookies, and transplanted whole.

### Reading beat reconstructing, twice

The item said both options drift and the second drifts silently. The answer
was to take neither.

**The stylesheets** are read as `<link>` `href` values off
`127.0.0.1:3000/user/login` and templated in verbatim. The forge spells its
asset version `17.0.2~gitea-1.22.0.mldsa-pq3` where `/api/v1/version` answers
`17.0.2+gitea-1.22.0.mldsa-pq3`; any reconstruction would have encoded that
tilde-for-plus and broken on the release that changed it. Keeping the query is
what stops a browser serving six-hour-old `CSS` after an upgrade, because the
forge sends `max-age=21600`. Loopback, not `nginx` or the public name: no
`TLS`, no `DNS`, no allow list, and it answers mid-reload.

**The navbar** took two wrong turns before this. First it was a hand-made bar
with nine plain links; the forge shows five, because the logo is the dashboard
link and the rest live behind the bell and two dropdowns. Then it was
`Forgejo`'s markup with `Forgejo`'s five links and `Forgejo`'s icons, which
still was not the same, and never could be: a file on disk cannot know who is
reading it, so it has no avatar, no name, no unread count, no "Your profile",
no "Starred", no "Sign out".

The browser does know. It carries the viewer's cookies, so the page fetches
`/explore/repos`, lifts `<nav id="navbar">` out with `DOMParser` and swaps it
in - 13.5 `KB` of navbar out of 99 `KB`, once per load, because the forge has
no fragment endpoint. What appears is the menu that viewer gets anywhere else
on the instance, **including whatever a later release adds**. The
hand-maintained link list, the last thing here that could rot, is gone.

One fix-up is needed: the fetched page marked its own link active, so every
`active` is cleared and set on this page instead. Leaving it would show the
viewer standing somewhere they are not.

### Confirmed against a signed-in save

Every check below ran signed out, which proves the mechanism and not the
result: a file on disk cannot know who is reading it, so the thing being
claimed could only be confirmed by the person reading it. The page was saved
from a signed-in browser on 2026-12-18 and its `<nav id="navbar">` diffed
against the same element in a saved `/explore/repos` - 125 lines of structure
against 108, and all three differences belong there.

`active` sits on this page rather than on `Explore`, which is the fix-up
working. The `active-stopwatch-popup` block is still inside the nav here,
because the script the forge loads normally lifts every `tippy-target` out
into a tooltip elsewhere in the document; `index.css` carries
`.tippy-target{display:none!important}`, so this is a difference in the `DOM`
with no pixel behind it. And two anchors that `Forgejo` ships with an empty
`href` resolve here against this page's own address rather than being stripped
by that script - both sit inside `tw-hidden` or `tippy-target`, so neither can
be reached.

Everything else is identical in class names, `href` values, text and nesting
order: the logo, the mobile block and its three links, Issues, Pull requests,
Milestones, Explore, the logout form, the bell with its unread count, the
create menu and its three items, the avatar, "Signed in as", Your profile,
Starred, Subscriptions, Settings, Help, Site administration and Sign out.

### There is no frozen copy behind it, and that was the point of a question

The fallback was justified as what a viewer with `JavaScript` off would see.
That was wrong twice. `Forgejo` ships
`<noscript>This website requires JavaScript</noscript>` and strips its own
`no-js` class at load, so that viewer is not supported by the forge either -
and this page fetches its own table, so with scripting off there is nothing
here to look at. The other justification was this fetch failing; but it fails
when the forge is unreachable, and a frozen menu of links into a down forge is
worse than no menu. All that remains on failure is the logo, so the page is
not a dead end.

`class="no-js"` stays on the body, for a reason that is real rather than the
one first given: `index.css` keys exactly one rule on it, the backdrop that
lets an open `<details>` dropdown close when you click away. Every menu in the
fetched navbar is a `<details>`, and no forge `JavaScript` runs here to work
them, so without that class they would open and never shut.

### Sixteen checks, and every new one proved to fail

A renamed asset renders as unstyled `HTML` rather than as an error, and a
navbar that quietly stops being fetched looks fine until you notice it is
nobody's. So both are checked at both ends, and each check was broken on
purpose first:

| check                                                 | proved by                                  |
| ----------------------------------------------------- | ------------------------------------------ |
| `Ansible` refuses the page when no stylesheet matches | overriding the pattern; the converge stops |
| every asset the page names returns 200                | renaming `index.css` in the fixture        |
| the navbar is fetched, not frozen                     | removing the `realNavbar()` call           |
| this page is the active item                          | skipping the fix-up, which leaks `Explore` |
| the forge being down leaves the logo                  | making the fallback a no-op                |

### What is still ours

Six rules: the sortable-header cursor and its arrow, the no-wrap cells, and
one colour for `running`, because `index.css` ships green, red, yellow, orange,
grey and teal labels and no blue. Every one uses a theme variable, so
`forgejo-auto` follows the browser between light and dark with no media query.

**Two things do not work here and cannot**, both because the forge's own
`JavaScript` is not loaded: the mobile hamburger, which needs a handler, and
"Sign out", which posts through a `CSRF`-protected form whose token that
script supplies. The dropdowns do work, being `<details>`.

## Port `PSScriptAnalyzer` to `dotnet-sdk-10.0` and retire the 24.04 image

One repository's publish job builds in a `bobbalisa-ci:24.04` container, and
that container is the only thing keeping 24.04 in
`forgejo_runner_ci_image_releases`. Noble stopped being a publication target on
2026-12-17 - no host this estate configures runs 24.04, and no workflow passes
`noble` to an upload script - but the image is still built on all three runner
hosts because this job pulls it.

Measured 2026-12-18:

- Upstream's `Engine/Engine.csproj` targets `net8;net462`.
- 26.04 and 26.10 carry `dotnet-sdk-10.0` and nothing older. There is no
  `dotnet-sdk-8.0` candidate on either.
- Microsoft's own `prod` feed for 26.04 carries `powershell` and no `dotnet-sdk`
  at all, so the archive is the only source of an SDK and it offers one version.

**`pwsh` is no longer the obstacle, and the workflow's comment saying it is has
gone stale.** Microsoft publishes a `resolute` feed, and this workstation
installs `powershell` 7.7.1 from it today. Only the SDK pins the build to
noble.

So the work is upstream's target framework, carried as a patch here or taken
from upstream once it moves - a port rather than a flag, which is why this has
not been done already. It is also why nothing is broken meanwhile: the package
is `Architecture: all`, carrying intermediate language and scripts, so where it
was built does not constrain where it installs, and one build still serves
every series.

What finishing it buys: 24.04 comes out of the release list, which is three
fewer images to build and keep current across `homelab`, `acermagic` and
`bobse16`, and one fewer apt repository pinned to a release nothing else here
uses.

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

## Done: `uci` changes now reload only the service that owns them

**Each `uci` task notifies the handlers for the packages it touched, and
nothing else.** Done 2026-12-18. Adding a name to a `dnsmasq` list used to
report `changed=5` - the list task and all four reload handlers - and drop
every wireless station; it now reloads `dnsmasq` alone.

Measured in check mode, which writes nothing to the device, one key at a time:

| what differs                           | handlers that fire |
| -------------------------------------- | ------------------ |
| a `dhcp` option (`cachesize`)          | `dnsmasq`          |
| a `wireless` option (`radio0.channel`) | `wireless`         |
| **a `dhcp` list, the reported fault**  | **`dnsmasq` only** |
| nothing                                | none; `changed=0`  |

`vars/main.yml` carries the package-to-handler map and `uci.yml` extracts the
notify list from it. The list pass is exact rather than conservative: it
already builds the operations it will run, so the packages are the keys in
that list. The other two compare each desired value with the current key
space, where absent counts as different, so they can only over-notify.

### What the inference found on the way

**Four packages were being written and never applied.** `system`, `dropbear`,
`acme` and `ddns` all have `uci` keys here and had no reload wired to them -
the old scheme notified the same four handlers regardless, none of which reads
their configuration. Hostname, timezone, log size, the `LED` triggers, the
`NTP` servers and sixteen `ddns` options were all committed to `/etc/config`
and left not running, which is exactly the quiet fault this change risked
introducing and had in fact already arrived. `system` and `ddns` now have
handlers. `acme` needs none: each renewal run reads the file fresh.

**`dropbear` is mapped to nothing deliberately**, and it is the one entry that
is a decision rather than a fact. Its init script defines only
`service_triggers`, so a reload falls through to restarting the instance -
the `sshd` this play runs over, on the device's only management path, with no
second way in. A change to its four options therefore takes effect at the next
reboot. Those four have not changed since the role was written, and the
post-quantum host key item below replaces this binary anyway, which is the
right place to revisit it.

**The map is total, and `uci.yml` asserts it**, naming any package that has no
entry. That is what keeps "nothing to apply" an explicit statement with a
reason rather than an omission nobody notices.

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
