# The `tarpit`: making the forge public without feeding the crawl

The `tarpit` identifies a crawler by behaviour, so the repositories can go
public again. It hides links no person can see on the pages a credential-free
client can reach; a client that follows one into a path `robots.txt` forbids
has identified itself, and its address goes into an `nftables` set. Blocking
is off by default, so deploying it starts an observation run that records
everything and drops nothing.

It exists because the cheap control only works while the repositories are
private. An anonymous request for a private repository page can only ever be
a 404, so `nginx` can refuse it on the credential test alone — that is
`forgejo_nginx_require_cred`, and it costs about 2% of one core. Make the
repositories public and the same requests become real page renders, archive
generation and git operations. The `tarpit` is the signal that replaces the
credential test.

## What the traffic actually looks like

Measured on `racknerd` on 2026-12-04:

|                              |                                                        |
| ---------------------------- | ------------------------------------------------------ |
| `forgejo.service`            | 22.6% of one core, sustained, almost all of it 404s    |
| its journal                  | 531,060 entries and 106 MB of message text a day       |
| share of a 1 GB journal      | 58.4%, which had cut the journal's reach to three days |
| `nginx`, by contrast         | about 2% of one core, TLS handshakes included          |
| distinct addresses in a day  | 203,540, making 249,044 requests                       |
| addresses making one request | 83.8%                                                  |
| user-agent strings           | rotating Chrome and Firefox, all plausible             |

Neither the address nor the user-agent identifies anything. Three
mark-recapture estimates off 2026-12-02, 12-03 and 12-04 agree within 3.8% on
a pool of 1.19M to 1.24M addresses, so an address is a label for a single
request and a user-agent is a costume. A `blocklist` carried over from the
previous day would have caught 37.0% of a day's requests — worth having, and
not a solution on its own.

## How the pieces fit

`forgejo-tarpit` serves the maze and holds no privilege. It faces the
internet, generates every page from a hash of that page's own path, and
appends one line per hit to a spool. Nothing is stored: the
256 by 256 by 256 tree this replaces would have wanted 16.8M `inodes` against
the 8,355,840 this filesystem has, and 256 GB against 70 GB free.

`forgejo-tarpit-blocklist` is the only thing that can block. It drains the
spool every 60 seconds, applies the `allowlist`, writes a `SQLite` ledger and
keeps the `nftables` set in step. Splitting it this way means a flaw in the
HTML generator cannot reach `CAP_NET_ADMIN`.

The set lives in a table of this role's own, because `ufw` here drives
`iptables-nft` and rewrites `table ip filter` wholesale on reload. The drop
rule sits in `prerouting` at `raw` priority, before `conntrack`, so a dropped
crawler costs no state entry. A counter on that rule is the whole instrument —
no logging needed.

## The four guards, and why each is there

**Only credential-free pages carry links.** The map yields the empty string
for any request with a cookie or an `Authorization` header. Without this, a
signed-in browser that speculatively prefetches a hidden link has its address
dropped for 30 days, with logging off and nothing anywhere to explain it. The
maze also refuses to record a request that arrives with credentials, so a
stale tab or a pasted link cannot lock anybody out either.

**`robots.txt` forbids the maze.** A crawler that honours it never sees a maze
page, so following a hidden link is a choice the client made. The file is the
forge's own, read live and appended to rather than templated, because the
forge ships 56 `Disallow` lines and gains more across upgrades.

**The `allowlist` is enforced at insertion and fails closed.** An
unresolvable `forgejo_tarpit_allow_hosts` entry aborts the run and leaves the
spool in place, so an exemption can never quietly become an address that gets blocked.
`router.bobbalisa.org` is the case it exists for: every host on the estate
reaches the forge as that one address, so a single element there takes out the
whole site and not one crawler. Private, loopback, link-local and the reserved
ranges are exempt in the script and need no entry.

**The links are `display:none` with `aria-hidden`, not white-on-white.** A
crawler never evaluates CSS so it follows either, and a screen reader respects
the first and reads the second out loud.

## Turning it on

Set `forgejo_tarpit_enabled` and converge. Blocking stays off:

```yaml
forgejo_tarpit_enabled: true
forgejo_tarpit_allow_hosts:
  - "router.bobbalisa.org"
```

**The ledger was seeded once from the logs, and the command that did it has
been removed.** On 2026-12-04 the union of fifteen access logs on `racknerd`
yielded 1,795,311 addresses from 5,275,202 lines — every address that had
asked for something a credential-free client could not have been shown. That
started the table at its plateau instead of climbing to it over a fortnight.

The command is gone rather than documented-with-a-warning because its test
stops being true the moment a repository goes public: the same scan would then
block every legitimate reader of the site. There is no safe second run, so
there is no reason to keep a way to make one. `drain` is how addresses are
added from here on, and the report counts only `source='maze'`, so the seeded
rows never flatter the catch rate.

## Reading the result

```bash
forgejo-tarpit-blocklist --db /var/lib/forgejo-tarpit/ledger.sqlite3 \
    --access-log /var/log/nginx/access.log report
```

The report answers both questions the experiment was set up to answer. The
first is whether additions have slowed, as a per-day histogram; expect a knee
inside two weeks, because at 18.8% of the pool sampled a day a 30-day table
reaches 94.6% of it in a fortnight. The pool is larger than the 1.22M that
sampling estimated: the one-shot seed found 1,795,311 addresses outright, for
111 MB of kernel slab at a measured 65 bytes an element. That is 72% of
`forgejo_tarpit_nft_set_size`, so watch the headroom rather than assuming it.

The second is the one that decides the flip: for every address the maze
caught, how many other requests it made **before** being caught. That is what
a public repository would have cost per crawler. The share caught before any
other request is the share that cost nothing.

Comparing the running cost against the credential test will always favour the
credential test — 2% of one core and no memory is hard to beat. That is the
wrong comparison, because the two are not alternatives: the credential test
only works while the repositories are private. Judge the `tarpit` on the lead
time instead.

## Arming it, and clearing a mistake

```yaml
forgejo_tarpit_blocking: true
```

To release an address before its 30 days are up:

```bash
forgejo-tarpit-blocklist --apply clear 198.51.100.7
```

Entries refresh themselves rather than the table relearning the same pool:
with 18.8% of the pool seen again each day, an address already in it has a
99.8% chance of turning up again inside 30 days.

## Things worth knowing before they surprise you

`nginx` caps a single quoted parameter at 4,095 bytes — 4,090 loads and 4,096
does not. So the 256 entrances are spread over `forgejo_tarpit_link_chunks`
maps, eight by default at about 2.2 KB each. The rotation refuses to write a
file that would exceed the cap and names the number to change.

The entrances rotate daily and the maze underneath does not. Rotating the
salt would reshape the whole maze every night, which gains nothing — a
crawler's stored URLs generate fresh pages anyway — and would mean a page
somebody has open no longer agrees with the server. The date is mixed into the
entrance seed instead, so rotation needs no stored state.

Links are injected before `</body>`, not after `<body>`. The forge's body tag
carries attributes that change across versions, and `nginx` does literal
matching only, so there is no opening tag to match; injecting after `</head>`
would put content outside the body. The cost is that a crawler reading only
the first few KB of a page would miss them.

Maze pages gzip from 8,413 bytes to 1,756 on the wire, so a day of maze
traffic at the arrival rate measured here is around 350 MB, falling as the
pool saturates.

A 60-second drain interval rather than a path unit costs about one request per
address, because the crawl averaged 1.22 requests per address. A path unit
would restart the drain the moment it finished, which is a hot loop rather
than immediacy.
