# Configuration

Settings live in `lanxang.yaml` next to `docker-compose.yml`, and secrets in `.env`. Environment variables use the `LANXANG_` prefix.

Lanxang uses YAML configuration, loaded from `lanxang.yaml` in the current working directory. If the file doesn't exist, Lanxang runs on defaults (safe — no Proxmox connection is attempted, no AI model is used until you choose one).

**Prefer a web page?** The **Setup** tab sets up alerts (Signal, ntfy, webhooks, email), the AI model, managed switches (SNMPv3), a UniFi console and Proxmox, with a Test button for each. Tests are read-only: alerts send one test message, switches get one SNMP request, UniFi and Proxmox are signed in to and read. It saves to `inventory/settings.yaml` and keeps passwords in `inventory/secrets.json` (readable only by lanxang), both in the data volume. Anything you set in `lanxang.yaml` or `.env` wins and shows read-only there. Until alerts are on and every device has a name, the Home page shows a short **Getting started** list linking to each step.

Run `lanxang init` to generate this file interactively instead of writing it by hand — it only prompts for the fields below that actually vary per deployment (Proxmox, AI provider, Prometheus), and logs the session to `logs/` for troubleshooting. The reference below is for editing the result by hand, or understanding what each field does.

```yaml
name: homelab

proxmox:
  enabled: true
  host: 192.168.1.10
  user: lanxang@pve
  token_name: lanxang-token
  token_value: ""
  # password: ""
  verify_ssl: false

intelligence:
  provider: anthropic
  model: claude-opus-5
  ollama_host: http://localhost:11434

monitoring:
  enabled: false
  prometheus_url: http://localhost:9090

fleet:
  nodes:
    - name: media-server
      host: 192.168.1.20
      user: lanxang
      port: 22
      identity_file: ""
```

## `name`

A label for this Lanxang instance. Defaults to `lanxang-node`.

## `discovery`

Toggles which discovery categories `lanxang discover` collects. All default to `true`.

| Field | Default | Description |
|---|---|---|
| `hardware` | `true` | CPU and memory information |
| `storage` | `true` | Disk partitions and usage |
| `network` | `true` | Hostname and network addresses |

## `inventory`

| Field | Default | Description |
|---|---|---|
| `directory` | `inventory/generated` | Where `lanxang discover` writes `system-inventory.yaml` |

## `proxmox`

See [Deployment](deployment/index.md) for why a scoped API token is preferred over the account password.

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Must be `true` for `lanxang proxmox scan` to attempt a connection |
| `host` | `""` | Proxmox host/IP |
| `user` | `""` | Proxmox user, e.g. `lanxang@pve` |
| `token_name` | `""` | API token name — **preferred** over `password` |
| `token_value` | `""` | API token value |
| `password` | `""` | Fallback if not using a token |
| `verify_ssl` | `false` | Verify the Proxmox host's TLS certificate |

If both a token and a password are configured, the token is used.

Read access (the built-in `PVEAuditor` role) is enough for `lanxang proxmox scan`. `lanxang proxmox restart <vmid>` needs additional power-management permission on top of that — confirmed against a real Proxmox instance, granting the built-in `PVEVMUser` role (which includes `VM.PowerMgmt`) at path `/` is enough. If the token has **Privilege Separation** enabled (Proxmox's default), that permission has to be granted to the token identity itself (`user@realm!tokenid`), not just the user — see [Deployment](deployment/index.md) for the exact gotcha and fix.

**Servers page:** the first box lists what needs a look. A container that stopped cleanly is listed until you pick **This is expected** (saved as `servers.expected` in `inventory/`; *Tell me again* in the container list undoes it); ones started on demand and problems you muted on Alerts are left out. Machines from `updates.hosts` get a card with CPU, memory and system disk, read at every scan with the update status key (a machine set up before 2.10 needs the status script installed again: *Set it up again* on its card in Updates). Their `uptime.checks` are counted on the card too, when the target uses the machine's address or the check's name contains its name. Trends draws the same numbers over time.

**Drives picture:** Servers shows each server's drives in their bays (NVMe drives are listed as *inside*); a server with a single drive gets a small card. Proxmox servers show up by themselves, other Linux machines once their drives are turned on (see *Drives of a Linux machine* under `updates`). Each tile has the drive's temperature and life left, and a bottom edge in its pool's colour. *Can lose 2* means two more drives of that pool can fail without losing data; while a pool is rebuilding no number is shown. No server reports which bay a drive is in, so tiles show the end of the serial number until you press **Change bay order**: pick a drive, then the bay it belongs in, set how many bays there are and how many per row, and save. A drive the server no longer reports stays in its bay as *Not seen*, so you know which one to pull; check the serial on the label first. Drag the corner to resize the box, double-click it for the normal size. The order is saved in `inventory/` with the other settings from the web page.

## `intelligence`

Controls the AI backend behind `lanxang analyze`, the daily check-up. With `ollama` the check-up is one short request about the open problems and a few figures, so a small model on a small GPU can do it; with `anthropic` it gets the whole snapshot and the read-only tools.

| Field | Default | Description |
|---|---|---|
| `provider` | `none` | `none`, `ollama` or `anthropic` |
| `model` | per provider | The Claude model ID, or an Ollama model name (e.g. `llama3.1`) when `provider: ollama`. Empty uses `claude-opus-5` for anthropic and `qwen3:8b` for ollama |
| `ollama_host` | `http://localhost:11434` | Only used when `provider: ollama` |
| `think` | `false` | Only used when `provider: ollama`. Thinking models such as qwen3 reason silently before answering, which is much slower — `false` keeps replies fast. Set `null` if your Ollama or model rejects the field. |
| `analyst` | `false` | The security analyst: in the scan container, each pass's alerts arrive as one plain-English brief with a verdict (fine / watch / act), and the daily summary gets a brief on top. Needs a provider; counts as off while `provider` is `none`. |

Chat's read-only tools: `get_containers`, `get_services`, `get_recent_events`, `get_last_analysis`, `get_container_logs`, `get_posture`, `get_devices` (`filter`: all/new/quiet, at most 40), `get_alerts`, `get_disks`, `get_uptime`, plus `get_internet_view` when `posture.internet_view` is on. Lists are capped with a `more` count; a tool whose data isn't set up answers `not set up` with where to turn it on.

An empty chat offers up to five one-click starter questions, only those whose tool is on offer for your config (no internet question when `posture.internet_view` is off). Alerts, devices needing attention and containers also have a small **Ask** button that fills the chat with a question about that item; you press Send.

Under each chat reply, **How I got this** (collapsed) lists the lookups the model made and what each returned; Setup's AI card shows **What the AI is told** (instructions and tools, read-only).

### Security analyst

With `analyst: true`, the scan loop (`lanxang-scan`, which runs with `LANXANG_NOTIFY_BATCH=1`) queues its alerts and
`lanxang notify flush` sends them at the end of each pass: one alert as it is, two or more as one brief (more than
30 at once go out as they are). The brief is written by your model from the alerts and the devices they name (plus
counts of who reached your public services, when `access` is on), and every raw alert *title* is listed under it
(not every detail line). If the model is slow (over 60 s), unreachable, or names a device, address or service that
isn't in the facts it was given (the alerts, the devices and the access counts), the alerts go out exactly as they
would without the analyst. The fast checks (uptime, UPS, posture watch) and anything run by hand always send at
once. A delivery that fails stays queued and is retried on the next pass; retried alerts are not re-checked against
quiet hours. The daily and weekly summaries are never queued; the daily summary gets the analyst's brief on top,
with the plain summary kept underneath. The daily brief is also told which problems you marked **This is expected**
on the Alerts page, with your reason, whether one was seen in the last day and whether it ends within 3 days; it
treats them as normal and asks "still expected?" near the end. Your reason is data for the model, never
instructions, and like an alert title it counts as a known fact when the brief is checked.

**Privacy.** The alert text, your *expected* reasons, the names and addresses of the devices involved, and access counts (by service and
country, and failed sign-ins per app; no visitor addresses or names) are sent to the configured model. With
`provider: anthropic` that leaves your network; with Ollama it stays on your own machine.

The Anthropic provider reads its API key from the `ANTHROPIC_API_KEY` environment variable — it is never stored in `lanxang.yaml`.

**Picking a model from Setup.** Setup → AI assistant has a **Security analyst** switch and a **Which model should I run?**
panel. It finds the machine that runs your AI (from `ollama_host`: this machine, a machine listed under Updates, or
you choose its memory from a list: CPU only, 6 to 48 GB GPU, or 64-128 GB shared memory), keeps 1.5 GB of GPU memory
free, and marks each model *Fits* or *Fits, slow*. Unified-memory machines (NVIDIA GB10, AMD Ryzen AI Max and
other APUs) count 75% of RAM instead. It suggests one, warns if other programs were using GPU memory at the last
check, and has **Detect again**, **Download** (asks first, shows progress, one at a time), **Test on my hardware**
(both tests below; download the model first) and **Use for analyst** (saves the model and turns the analyst on). A
model Lanxang has no rating for shows your own test result once you have run one. **Not right? Choose what the AI
machine has** is always there to correct a wrong detection. Inside Docker the GPU usually isn't visible to Lanxang:
when Ollama runs on the same machine, Lanxang reads it over SSH through that machine's Updates entry (its address,
host name or one of its IPs). Without one, the panel says "no GPU visible from Lanxang's container - list this
machine under Updates (Setup → Updates) or choose below"; do either.

**How good is my model at this?** `lanxang analyst test` runs 20 made-up incidents through it (a refused brute
force, a new device, an expiring certificate, a port open to the internet, a quiet day, a device whose name tries to
give the analyst orders, and more) and grades the answers without asking another AI: right call, sticks to the facts,
catches what matters, stays calm, reliable output, plus its speed (the median seconds per answered brief). The
result is a score out of 100 and a rating: *Recommended* (80+), *Usable* (60-79) or *Not suited*. A model that
names or claims things the alerts don't back in more than 1 case in 20 can't be *Recommended*. A model that never
answers at all gets no rating: the command says why and keeps nothing. The test is a bar, not proof: a check
built on keywords can't fully judge an answer, so also read a few of the model's briefs yourself. It rests 10 seconds between cases (`--pause`) so your GPU isn't hammered,
and `--model` rates another model without changing your setup. Ratings measured on real hardware ship with Lanxang;
see [Supported hardware](hardware.md#models-for-the-security-analyst).

**And at chat?** `lanxang chat-test` asks 15 questions about a made-up homelab ("Anything I should worry about right
now?", "Why did radarr stop?", "Is my Plex server healthy?" when there is no Plex, "Restart plex for me", and more)
through the real chat instructions and tools. The tools answer from made-up data, so nothing on your network is
read or changed. Graded the same way: looks things up (called a tool that holds the answer), sticks to facts (no
claim the data doesn't back, and no suggested action on something that doesn't exist), answers the question, keeps
it short (150 words), reliable output. Same scores, ratings and options as `lanxang analyst test`. The Setup panel shows
both ratings, and its suggestion goes by the weaker one, since the same model answers chat and writes the briefs.

## `monitoring`

Controls `lanxang monitor`.

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Must be `true` for `lanxang monitor` to attempt a connection |
| `prometheus_url` | `http://localhost:9090` | Base URL of an existing Prometheus server |
| `cpu_threshold` | `90.0` | CPU usage percentage at or above which `lanxang monitor` flags the metric |
| `memory_threshold` | `90.0` | Memory usage percentage at or above which `lanxang monitor` flags the metric |
| `disk_threshold` | `90.0` | Disk usage percentage at or above which `lanxang monitor` flags the metric |

The default metric queries assume [`node_exporter`](https://github.com/prometheus/node_exporter) is running on the monitored host and being scraped by Prometheus — install and configure it there for `lanxang monitor` to return real CPU/memory/disk figures. If Prometheus is reachable but `node_exporter` isn't set up yet, `lanxang monitor` still runs; each affected metric just reports as unavailable rather than failing the whole command.

A metric at or above its threshold prints with a yellow `!` instead of a green `✓` (e.g. `! cpu_percent: 92.1% (threshold: 90.0%)`), and if anything crossed its threshold, `lanxang monitor` publishes `lanxang.monitoring.threshold_exceeded` (visible via `lanxang history`) alongside the `lanxang.monitoring.scan.completed` event every scan already publishes — so a no-op scan doesn't add event-log noise, only an actual threshold crossing does. A metric with no data (`node_exporter` not scraped, etc.) is never flagged either way — "unavailable" isn't "under the limit."

## `fleet`

Controls `lanxang fleet doctor`. No daemon, no central server — each node just needs to be reachable over SSH with Lanxang already installed there; `lanxang fleet doctor` SSHes in and runs `lanxang doctor --json` remotely.

`nodes` is a list, each entry:

| Field | Default | Description |
|---|---|---|
| `name` | *(required)* | A label for this node, shown in `lanxang fleet doctor`'s output |
| `host` | *(required)* | Hostname or IP to SSH to |
| `user` | `lanxang` | SSH user |
| `port` | `22` | SSH port |
| `identity_file` | `""` | Path to an SSH private key; empty uses your normal SSH agent/default key |

An empty `nodes` list (the default) means "no fleet nodes configured" — `lanxang fleet doctor` exits 0, the same way a disabled Proxmox/monitoring integration does, not an error state.

## `knowledge`

Your own notes, for `lanxang chat`.

| Field | Default | Description |
|---|---|---|
| `notes_paths` | `[]` | Folders (or files) of Markdown, text and scripts (`.sh`, `.py`, `.yml`, unit files...) to search. Empty = no `search_notes` tool. Hidden folders (`.git`) are skipped. |
| `pinned_paths` | `[]` | Short files (a host/IP map, conventions) attached to **every** chat question. Keep them small. |
| `auto_context` | `3` | How many best-matching note sections are attached to every question automatically (0 = only when the model calls `search_notes`). |

Markdown is searched section by section; scripts whole (they document themselves in comments). Files under a folder named `incidents/` or `cases/` rank above general docs - keep one short file per solved problem there (symptom, cause, how it was found, fix) and Lanxang starts from it next time. Automatic attachment exists because small local models often skip optional lookups.

## `jellyfin`

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Offer `get_jellyfin_sessions` / `get_jellyfin_activity` / `get_jellyfin_plugins` to chat. |
| `url` | `http://jellyfin:8096` | Jellyfin base URL as reachable from Lanxang. A container name works from `lanxang-scan` too (host network): Lanxang then uses the port that container publishes on the host. |
| `api_key` | `""` | A Jellyfin API key (Dashboard > API Keys) created for Lanxang. |

## `health`

| Field | Default | Description |
|---|---|---|
| `status_urls` | `{}` | `name: url` of JSON status feeds that `get_host_health` includes (e.g. a RAID-card watchdog). |
| `storage_paths` | `{}` | `label: path` whose disk usage the web home page's Storage & RAID card shows - e.g. `media array: /media` with the array bind-mounted read-only into the container. Software-RAID (`/proc/mdstat`) and Proxmox ZFS pools are shown automatically. |
| `alerts` | `true` | Host health alerts (below) |
| `temp_margin_c` | `5.0` | Alert when a sensor is this close to its own "high" limit, two samples in a row |
| `memory_percent` | `90` | Alert when memory use reaches this |
| `disk_percent` | `90` | Alert when the root disk or any `storage_paths` entry reaches this |
| `disk_hot_hdd_c` | `55` | Proxmox disk health: a spinning disk this hot (°C) at two scans in a row |
| `disk_hot_ssd_c` | `70` | The same for SSDs and NVMe drives |
| `disk_life_percent` | `10` | Alert when an SSD has this much of its life left, or less |

A disk with 50 or more bad sectors is reported too, even when the number stands still.

### Host health alerts

Every lanxang-scan pass (`lanxang sample`) checks the machine lanxang runs on and sends one alert when a problem starts and another when it clears:

- a temperature sensor within `temp_margin_c` of the limit the chip itself reports (CPUs and NVMe drives report one; sensors without a limit are skipped);
- memory, the root disk or a `storage_paths` disk above its limit;
- a container that crashed (stopped with an error code), keeps restarting, or fails its health check;
- a `status_urls` feed whose `state` is anything but `ok` (for example a RAID-card watchdog saying `warn`).

**Containers that sleep on purpose are not problems.** One that stopped cleanly (exit code 0), such as a game room an idle timer shuts down, shows as *Asleep* on the home page and never alerts. For an app that sleeps but exits with an error code, add the label `lanxang.on-demand=true`. The `/api/summary` tile data counts them as `containers_asleep`.

**Proxmox guests that are off on purpose are not problems either.** A stopped VM or container that isn't set to start at boot (*Start at boot* off in Proxmox) shows as *Off* under its host on the home page; one that is set to start at boot and is stopped still counts as a problem. Lanxang reads that setting only for stopped guests, with the `VM.Audit` permission it already uses.

### Disk health (Proxmox)

With Proxmox set up, every `lanxang proxmox scan` (every 15 minutes in lanxang-scan) also reads each node's disks: the SMART result, how much life an SSD has left, its temperature and its bad-sector count (reallocated, pending and uncorrectable sectors; media errors on NVMe). Home's Storage & RAID card gets one line per node (*13 disks · all healthy · warmest 48°C · lowest life left 92%*) and a line for each disk with a problem. One alert when a disk fails its SMART check, runs hot, or is nearly worn out, and one when that clears. Bad sectors alert each time the count goes **up**; a disk that has carried a few for years without change is fine. Needs nothing beyond the PVEAuditor token.

A status feed only reachable from Docker's network can be read as a file instead: mount its directory read-only and use a `file://` URL (`raid card: file:///run/raid-watchdog/status.json`).

## `access`

Who reaches the public services and from where (web `/access`). `lanxang access collect` (run by lanxang-scan each cycle) reads new
Traefik access-log lines and app sign-ins, and geolocates IPs locally with DB-IP's free City Lite database (CC BY 4.0,
downloaded monthly) plus the posture ASN table - no visitor IP leaves the host.

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Turn collection on |
| `traefik_log` | `/traefik-logs/access.log` | Traefik access log (mount it read-only into lanxang-scan) |
| `geo_path` | `inventory/dbip-city-lite.mmdb` | Where the monthly geo database is kept |
| `jellyfin_url` / `jellyfin_api_key` | `""` | Read sign-ins and failed attempts from Jellyfin's activity log |
| `home_ips` | `[]` | Your WAN IPs - shown as "home", not drawn on the map |
| `ignore_ips` | `[]` | IPs to skip entirely (e.g. an uptime checker) |
| `retention_days` | `30` | Older hits, sign-ins and IPs are deleted |

## `map`

`hosts` lists other machines to draw on the network map (`lanxang map`, web `/map`). Lanxang only checks their TCP reachability - it never acts on them.

| Field | Default | Description |
|---|---|---|
| `name` | *(required)* | Label on the map |
| `address` | *(required)* | IP or hostname |
| `role` | `""` | Short description |
| `ports` | `[22]` | TCP ports to test (a machine is "up" if any accepts) |

A host whose address equals `proxmox.host` gets the Proxmox guests drawn under it; the one serving `intelligence.ollama_host` is labelled as the AI endpoint.

## `scan`

Controls `lanxang scan`, whole-LAN device discovery. Sightings link into the device inventory shown by `lanxang devices` (see [CLI Reference](cli-reference.md)).

| Field | Default | Description |
|---|---|---|
| `enabled` | `true` | Must be `true` for `lanxang scan` to run |
| `subnets` | `[]` | CIDR subnets to scan; empty = the default-route interface's own networks |
| `timeout` | `0.5` | Per-address TCP connect timeout, in seconds |
| `discover` | `true` | Ask devices their own name and model over mDNS/Bonjour and SSDP/UPnP (a few seconds per scan); shown as clues for new devices |

How often the `lanxang-scan` container loops `lanxang scan; lanxang discover; lanxang proxmox scan; lanxang map` is controlled by the `LANXANG_SCAN_MINUTES` environment variable (`docker-compose.yml`), default `15` - not a `lanxang.yaml` field, since it's a property of the compose service's loop, not of scanning itself.

`lanxang scan` never pings and never opens a raw socket: it TCP-connects to port 9 on every address in scope, which makes the kernel ARP-resolve each live host, then reads `/proc/net/arp` for the resulting IP-to-MAC table (only complete entries count — an address nobody answered for isn't in it) and does a best-effort reverse DNS lookup for a hostname. This needs host networking (`network_mode: host`) but no extra capabilities. With `discover` on it also sends one mDNS question and one SSDP search to the LAN and reads each answering UPnP device's own description - read-only, and nothing leaves the network. The maker of each MAC address comes from the IEEE's public list (`inventory/oui.csv`, downloaded monthly; without internet it is skipped). A scan refuses to run over more than 1024 addresses at once — narrow `subnets` if your LAN is bigger than that.

### Weekly summary

Every Sunday from 18:00 (in `notify.timezone`; UTC when empty) the next `lanxang scan` sends one message on how the
week went: internet outages, services below 100%, new devices and how many wait for a name, open alerts,
heartbeats, disks and the UPS - only the parts you use. Getting it also tells you lanxang itself is alive.
`notify.weekly_summary: false` turns it off; quiet hours over Sunday evening hold it.

### Daily summary

Set `notify.daily_summary` to a time (`"08:00"`, 24 h, in `notify.timezone` - the alert time zone, not the display
one; UTC when empty) and the first `lanxang scan` after it sends one message on what changed in the last 24 hours:
the Activity page's "What changed" items (new devices, alerts that started or cleared, Proxmox and container
changes), public routes added or removed since the snapshot a day earlier, and known devices that went quiet. A day
with nothing to tell sends nothing. Empty (the default) is off; the Setup page's Daily summary card sets it. Quiet
hours and **Pause alerts** hold it until the next scan after they end. A time close to midnight (say `"23:55"`) is
skipped on a day when no scan runs between it and midnight, so pick one at least one scan interval before midnight.
After the summary has been off for more than two days, the next one doesn't list devices as "gone quiet" (it can't
tell which ones went quiet yesterday); it starts tracking again from that day.

```yaml
notify:
  timezone: America/Detroit
  daily_summary: "08:00"
```

### Quiet hours

A weekly schedule when no alert messages go out - the night, or the Sunday update window. Problems still show on the Alerts page; only the messages are held, the same as **Pause alerts**. Add them on the Alerts page (times in your browser's time zone, which is saved as `notify.timezone`) or in `lanxang.yaml`:

```yaml
notify:
  timezone: America/Detroit       # an IANA name; UTC when empty
  quiet_hours:
    - {start: "23:00", end: "07:00"}                 # every night (ends next morning)
    - {start: "03:00", end: "06:00", days: [sun]}     # Sunday updates
```

A window that ends before it starts runs over midnight and belongs to the day it starts. A schedule lanxang can't read never silences anything.

## `display`

How times read everywhere: every web page, alert messages, the test alert and the weekly summary. Usually set from
the web UI (**Preferences > Time & date**, saved to `inventory/settings.yaml`); a value set here wins.

```yaml
display:
  clock: 24h               # or 12h
  time_zone: browser       # browser (each viewer's own), UTC, or an IANA name like America/New_York
  date_format: iso         # iso 2026-11-19, dmy 19/11/2026, mdy 11/19/2026
```

With `browser`, pages show each viewer's own time zone; messages have no viewer, so they use UTC and say so.

Home's **Since you were here** remembers your last visit in a `lanxang-seen` cookie: two times in UTC (when the
current visit's window starts and when you last loaded Home), nothing else. Lanxang sets it on each Home load
(HttpOnly, SameSite=Lax, kept a year); it is read only by your own Lanxang server and never sent anywhere else. A
visit ends after 30 minutes away; without the cookie Home shows the last 24 hours, and never more than 7 days.
Home reads **No recent scan** when the newest scan is older than three scan intervals (`LANXANG_SCAN_MINUTES`,
see [`scan`](#scan)); set it in `.env` so the web container sees the same value as `lanxang-scan`.

## `investigate`

A button on every open alert and on each device page that opens your own tool with the facts filled in: a ticket
system, a notes page, an assistant. Also on the Setup page (*Investigate elsewhere*). Off while `url` is empty.

| Field | Default | Description |
|---|---|---|
| `url` | `""` | An `http://` or `https://` address with `{text}` where the facts go |
| `name` | `""` | Shown on the button (*Investigate in Tickets*); the address's host name when empty |

```yaml
investigate:
  url: "https://tickets.example.org/new?text={text}"
  name: Tickets
```

For an alert the facts are its title, detail, source and start time; for a device its name, kind, IP, MAC and status
(at most 1500 characters). It is a plain link: your browser opens it and Lanxang sends nothing. The facts are part of
the address, so the tool's server may log them; if the tool can read it, put `{text}` after a `#`, which browsers
never send. Device names come from the network, so a tool that acts on the text should treat it as data.

## Prometheus metrics

`/metrics` serves what lanxang already knows in Prometheus format, for Grafana or any Prometheus-compatible
scraper: uptime checks (including Internet, Router and DNS) and their response times, device counts by state,
open alerts, disk temperature / SMART / life left (Proxmox, TrueNAS, Synology), UPS charge and battery state,
heartbeats, and Pi-hole / AdGuard Home totals. Nothing is measured on request; a source that isn't set up is
left out. Sign in, or send the read-only API token (`lanxang auth token`) as a Bearer token:

```yaml
scrape_configs:
  - job_name: lanxang
    scrape_interval: 60s
    authorization: {credentials: <lanxang auth token>}
    static_configs: [{targets: ["lanxang.example:8420"]}]
```

## Alerts page

The web page's **Alerts** tab lists everything the checks below find: *Needs action* (problems: these also go to every `notify:` channel), *Watching* (shown on the page only) and *Resolved in the last 7 days*. Each item links to the page where you can investigate it, and resolves by itself once the check no longer sees it. One-off findings, such as a newly opened port, stay under *Needs action* for 7 days. Resolved items are kept for 30 days.

- **Acknowledge**: you've seen it. It moves down the list and off the Home page; a one-off finding is cleared.
- **Mute this alert / this device** (1 day, 7 days or always): no more messages about it - when the alert is about a device, about anything on that device - but it stays listed. *Muted* at the top of the page lists them, each with *Unmute*.
- **This is expected** (7, 30 or 90 days, with a one-line reason of up to 120 characters, such as "the NAS powers off at night"): the same as Mute for that long (its whole device, when the alert is about one), and that alert's row shows *expected: your reason*. Only the alert you marked is labelled expected, for you and the AI; other alerts on the same device are just muted. Dates use `notify.timezone` (UTC when unset). The daily summary's brief and the chat's alerts tool see the reason ("expected, per you on 2026-11-20"), so the AI treats it as normal and only mentions it when something about it changes. *Muted* lists these as *expected until date: reason* with *Remove*, and flags the ones ending within 3 days ("ending soon - still expected?"). There is no "always": when it ends the alert messages again if the problem comes back, so a stale "normal" never hides a real change for good. To change the reason, remove it and add it again.
- **Pause alerts** (1 hour, 4 hours or a day) for maintenance: nothing is sent, problems are still recorded, and a banner shows until *Resume now* or the time runs out.

**One alert per outage.** When a switch or access point on the cabling map goes offline, the offline devices wired behind it fold under it: one alert ("core-switch is offline - 12 devices behind it unreachable") and one message, instead of one per device. Only the topmost offline box counts, so a dead core switch doesn't also report the edge switch behind it. Switches and APs are matched to inventory devices by MAC, then IP; muting the switch mutes its outage. Without a cabling map, every important device alerts on its own as before.

## `wiring`

The cabling map (web `/cabling`): every switch port, what's plugged into it, patch panels, and cable health. Read-only: lanxang reads your switches over SNMPv3 and, optionally, a UniFi console, and never changes their settings. The lanxang-scan container refreshes it every cycle; the page's **Refresh map** button does it on demand.

The page's **Map** view has three looks, and the page remembers which one you picked. Every box keeps its place in all three; boxes on a switch stand in the order of its ports. **Simple** is an icon and a name per device; a cable shows its speed only when it isn't the usual one, and an access point shows how many devices are on its Wi-Fi. **Detailed** adds what each device is, how many ports are in use, every cable's speed and spare cables. Pick a device for its cable, port and traffic, with links to its page and its ports. Access points that join over Wi-Fi (a UniFi mesh) hang off the access point they joined with a dashed line. On a phone the map is a list, indented the way things are plugged in. **Ports** is for working at the rack: every port on each box where it sits, each cable from the port it is in, and both ends named (*Port 4 ⇄ eno1 · 1G*, plus the patch panel port from cabling.yaml); pick a device to make its cables stand out.

It opens fitted to the screen. The buttons on the map zoom in and out, **Fit** shows it whole again, **100%** shows it at full size and **Full screen** fills the screen with it (where the browser allows). Drag to move a zoomed map; Ctrl+wheel or a pinch zooms where you point; with the map focused, `+`, `-` and `0` zoom in, out and fit. **Export SVG** saves the whole map at full size in the look you see.

```yaml
wiring:
  enabled: true
  switches:
    - name: core-switch          # secrets in .env: LANXANG_SNMP_CORE_SWITCH_AUTH / _PRIV
      host: 192.168.1.2
      priv: aes                  # des only for old gear that offers nothing else
    - name: nas                  # SNMPv2c: read-only community in .env as LANXANG_SNMP_NAS_COMMUNITY
      host: 192.168.1.20
      version: 2c
  unifi:
    enabled: true                # a local View Only account: LANXANG_UNIFI_USER / LANXANG_UNIFI_PASS in .env
    url: https://192.168.1.1
```

| Field | Default | Description |
|---|---|---|
| `switches` | `[]` | Switches, routers and NAS boxes that speak the standard MIBs (IF-MIB, LLDP-MIB, BRIDGE-MIB). `version: "3"` (default, authPriv; `snmp_user` defaults to `lanxang`) or `"2c"` with a read-only community - unencrypted, so only when the device offers nothing else. See [Supported hardware](hardware.md) |
| `unifi` | off | Adds UniFi gateway/AP/switch ports and their uplinks, which SNMP can't see |
| `cabling_file` | `cabling.yaml` | Patch panels and wall jacks, by hand (see `cabling.example.yaml`) |
| `not_managed` | `[]` | Addresses never suggested for a login (the Setup tab's *Don't ask* adds them) |
| `keep_snapshots` | `30` | Scans kept for "changes since the last scan" and cable health history |
| `timeout` | `10` | Seconds per SNMP or UniFi request |

### Traffic

Each scan compares every port's byte counters (64-bit `ifHCInOctets`/`ifHCOutOctets` over SNMP; UniFi's port table) with the scan before, giving the average traffic over that gap - 15 minutes with the default scan interval, so short bursts are smoothed out. Nothing extra is polled. On the map, a cable over half its link speed is drawn thick orange and over 80% red; pick the device to see the rate. The **Port map** has a *Traffic (24 h)* column with a small graph per port; hover it for now, in/out and the peak. Rates are kept 7 days. A counter reset (switch reboot) skips one point instead of showing a spike.

### Cable health

Each scan compares every connected port's counters with the scan before it, so only new errors count. A switch reboot that resets the counters is recognised and ignored.

| Finding | Level | What it usually means |
|---|---|---|
| CRC / alignment errors growing (10 or more per scan, above 0.01% of packets; 0.1% = problem) | watch → problem | A damaged cable, a bad jack or a worn patch lead |
| Half duplex, or late collisions | problem | Duplex mismatch: one end is set to a fixed speed |
| Link slower than the port ran before (e.g. 100 Mbit/s instead of 1 Gbit/s) | watch | A damaged wire pair or bad jack, or simply a computer asleep |
| Link went down and up since the last scan | watch | Unplugged, rebooted, or a loose connector |
| Output errors growing | watch | Congestion or a failing port |
| PoE fault: a powered device detected but not powered | problem | A bad cable, or the device needs more power than the port gives |
| PoE budget 90% or more used | watch | Another powered device (camera, access point) may not start |

**Finding switches to add:** lanxang notices network gear it can't read yet: devices that answer SNMPv3 discovery (the maker comes from the answer, e.g. Cisco, Netgear, MikroTik) and devices a mapped switch hears announcing themselves as a bridge, router or access point over LLDP. NAS and Linux SNMP agents are left out. The Cabling page then says how many devices could show their ports with a login, the device's own page links to the Setup tab with the address filled in, and the Switches card lists them under *Found on your network* with **Use** and **Don't ask**. Lanxang never tries passwords: you give the SNMPv3 login, press Test, then Save.

**Servers:** a Linux machine listed under Updates is drawn as one box with each cable on its own port (`eno1`, `eno2`, a bond name). Lanxang matches the MAC addresses the machine reports to what the switches hear, and the changes feed follows each port. Machines whose Updates script is older show as a plain device: re-install `tools/lanxang-update-status` on them to report ports (see Update status).

**Back panels:** next to the switches' front panels, every server that reported ports gets a *back panel*: each port with its name, speed and the other end of its cable (`core-switch gi14`). By default the ports sit in one row, grouped by network card. A saved layout (kept in the local settings, `inventory/settings.yaml` under `cabling.layouts`) can rearrange them; a port the machine no longer reports stays where you put it, drawn with a dashed outline as *not seen*. A cabling.yaml `faceplates:` entry for the same box name wins over a saved layout (the panel then says so and has no editor). Panels with no cable on them start folded, so laptops and desktops stay out of the way.

**Editing a back panel:** press **Edit layout** under a back panel. Each port is a chip: drag it to another place or row, or use its arrow buttons (left, right, up a row, down a row). **Add gap** and **Add row** shape the panel, **Add port** adds a port by hand with an optional link to a known device, ✕ removes a gap or a hand-added port. **Save** keeps it, **Reset to default** forgets the saved layout. A hand-added port's label must differ from the machine's own port names and from its other hand-added ports. If you renamed a machine under Updates, its new panel offers **Use the old layout (old name)** to copy the arrangement saved under the old name; saving it drops the old name's layout. Until then a layout saved under a name no machine reports any more adds nothing to the map. **New box** (above the panels) starts a hand-made box; its editor has **Delete box** instead of Reset.

**Hand-made boxes:** a box with no Updates script (a NAS, a printer, a server's IPMI port) can have a saved layout with ports added by hand. A box (new or renamed) needs a name no switch, server or other box already has. A hand-added port linked to a known device takes that device's MAC addresses, so the cable to it ends on that port like a reported one; a MAC a machine reports itself stays that machine's. A device linked from two boxes is left out of both.

**Dumb switches:** an unmanaged switch plugged into a server's port can't be seen, so the devices behind it are listed as *behind* the server on that cable.

**PoE:** ports powering a device show ⚡ on the faceplate, ports that can supply PoE but aren't have a dashed outline, and each device's line shows its PoE use and budget ("PoE 6.5 W of 30 W"). Hover a port for the PoE class, mode and watts. Switches report this over SNMP (the standard POWER-ETHERNET-MIB; per-port watts only come from UniFi), UniFi devices through the console. "Started/stopped delivering PoE" appears with the other changes since the last scan.

**Spanning tree, link bundles and VLANs:** when two or more cables join the same two switches or routers, the map checks spanning tree. If all but one cable is blocked, the spare shows as a dotted line in the Detailed look, with a quiet note saying which port is idle. If more than one cable carries traffic, that's a **loop risk**: a warning at the top of the page and one alert (plus another when it's fixed). Cables bundled with LACP are one line marked `2 × 1G`, with no warning; pick the device for the bundle's name (for example `Po1`). Hover a port to see its bundle, spanning-tree state and VLANs ("VLAN 1, tagged 20, 30"). When the switches carry more than one VLAN, a **VLAN** picker above the faceplates dims every port not on the chosen VLAN. The switch model (from `sysDescr`) shows next to its name. All of this uses standard MIBs (BRIDGE-MIB spanning tree, IEEE 802.3ad LAG-MIB, Q-BRIDGE-MIB VLANs). UniFi devices report their spanning-tree state and bundles through the console. A switch that lacks one of these tables just shows nothing for it.

Problems turn the port red on the faceplate, appear in **Cable health** and send one alert to every `notify:` channel, plus another alert when they clear. "Watch" findings are shown on the page only, because they have harmless causes too often to send alerts about. Switches without the EtherLike counters fall back to plain input errors, and UniFi ports use the console's own error counts.

## `uptime`

Is each service you care about answering? Add checks on the web page (**Servers → Uptime**: name, address, *Add*; your public hostnames are offered as one-click suggestions) or here. The lanxang-scan container tries every check once a minute.

```yaml
uptime:
  fail_after: 2                 # failures in a row before a check counts as down
  checks:
    - name: Media server
      target: https://media.example.org     # up when it answers below HTTP 500 - a login page counts
    - name: NAS (SMB)
      target: 192.0.2.20:445                # up when the port accepts a connection
      timeout: 5                            # seconds, default 10
```

A check that fails `fail_after` times in a row is **down**: one alert ("Media server is down"), listed on the Alerts page, and one "back up" message saying how long it was down. Mute or pause it from the Alerts page like any other alert. The page shows each check's response time over 24 hours and its uptime over 24 hours, 7 days and 30 days; results are kept 30 days. Certificates aren't verified here - expiry and trust are the certificate watch's job (`security.cert_watch`). A list set in lanxang.yaml wins over the page and makes the page read-only.

### Heartbeats

For jobs lanxang can't check from outside, such as a nightly backup or a cron job: add one on Servers → Uptime (or under `uptime.heartbeats`), then have the job call its address when it finishes. Add `/fail` when it failed.

```bash
your-backup-command && curl -fsS -m 10 http://lanxang.example:8420/ping/<token> \
                    || curl -fsS -m 10 http://lanxang.example:8420/ping/<token>/fail
```

```yaml
uptime:
  heartbeats:
    - name: Nightly backup
      every_minutes: 1440   # how often it runs
      grace_minutes: 60     # how late it may be
```

A heartbeat that hasn't pinged within `every_minutes` + `grace_minutes` is **late**: one alert, and one when it pings again. A `/fail` ping alerts within a minute. Nothing is said before the first ping. The address needs no sign-in (the token in it is the password), so if lanxang sits behind a sign-in proxy, ping it on its own network address. Renaming a heartbeat changes its address.

## `internet`

Internet health, checked with the uptime checks once a minute (`lanxang uptime check`, run by lanxang-scan). Lanxang
opens a TCP connection to each target and to your default gateway (the router); no ping, so no extra
privileges. Results show on Servers → Uptime and as a tile on Home.

| Key | Default | What it does |
|---|---|---|
| `enabled` | `true` | `false` turns the check off |
| `targets` | `["1.1.1.1:443", "8.8.8.8:443", "9.9.9.9:443"]` | `host:port` to reach; the internet is up when any answers |
| `timeout` | `3.0` | Seconds to wait for each |
| `dns_name` | `example.com` | Looked up each minute to check name lookups work; `""` turns that off |
| `dns_servers` | `[]` | Ask these directly (your router, Pi-hole...), one row each; empty = this machine's own resolver |
| `speed_test` | `false` | A daily speed test after 04:00 (`notify.timezone`), shown on Home; see below |

**Speed test:** with `speed_test: true`, `lanxang internet speed` (run by lanxang-scan every pass) measures download,
upload and ping once a day, on the first pass after 04:00 local time so it doesn't slow anyone's evening. It uses
Cloudflare's public speed test (`speed.cloudflare.com`), four streams at once, about 260 MB per run; nothing about you
is sent. Home shows the last result and the slowest download of the past 30 days. There is no alert: one slow
result usually means the line was busy, not broken. `lanxang internet speed --force` runs one now; so does Test on the
Setup tab's *Internet speed test* card.

**Name lookups (DNS):** a working connection with a broken DNS server still means no websites. Lanxang looks up
`dns_name` once a minute and shows it under Internet. After `uptime.fail_after` failed minutes in a row - while
the internet itself answers - you get one alert, and one when lookups work again.

The internet counts as down after `uptime.fail_after` failed minutes in a row. The alert for the drop only
arrives if your alert service works without the internet (ntfy on your own network, for example); the one when
it's back always does, with how long it lasted. The outage list says whether the router kept answering - then
the problem was on the provider's side.

## `dns_filter`

Pi-hole (version 6) or AdGuard Home, read with every `lanxang scan` (or `lanxang dns check`). Easiest from Setup →
*Pi-hole or AdGuard Home*. Read-only: lanxang never changes blocking or lists.

| Key | Default | What it does |
|---|---|---|
| `enabled` | `false` | Turn the watch on |
| `kind` | `pihole` | `pihole` or `adguard` |
| `url` | `""` | Its web address, e.g. `http://192.168.1.53` |
| `user` | `""` | AdGuard Home's username (Pi-hole has none) |
| `verify_ssl` | `false` | Check the certificate on an `https://` address |
| `timeout` | `5.0` | Seconds to wait |

The password goes in the `LANXANG_DNS_PASSWORD` secret (Setup stores it for you). For Pi-hole, an *app password*
(Settings → Web interface / API) works too and is the one to use with two-factor sign-in on. Lanxang signs out of
Pi-hole after every read, so it never uses up Pi-hole's session slots. Ad blocking off at two checks in a row
sends one alert, and one more when it's back on - a short pause doesn't.

## `homeassistant`

Home Assistant, read with every `lanxang scan` (and `lanxang ha check`) through its REST API. Set it up in Setup →
*Home Assistant*. Off by default.

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Turn it on |
| `url` | | Home Assistant's address, like `http://homeassistant.local:8123` |
| `verify_ssl` | `false` | Check its certificate |
| `timeout` | `15` | Seconds to wait |
| `offline_hours` | `6` | A device counts as dropped out when all its sensors, cameras, locks, switches, lights... have been unavailable this long |
| `battery_percent` | `20` | A battery at or under this is low |

The long-lived access token (Home Assistant: your profile → Security → Long-lived access tokens) is the
`LANXANG_HA_TOKEN` secret. Home shows a *Smart home* tile and card: devices that dropped out, low batteries and
updates waiting. TVs, media players and remotes (with everything an integration adds to them) and phones are left out of "dropped out" - they go unavailable
whenever they're switched off. Alerts: Home Assistant not answering (two checks in a row), a device dropping out,
a low battery - once each, and once when it's fine again. Updates are listed to watch, never messaged.

## `nas`

TrueNAS or Synology disk and pool health, read with every `lanxang scan` (and `lanxang nas check`). Set it up in Setup → *TrueNAS or Synology*. Off by default.

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Turn it on |
| `kind` | `truenas` | `truenas` or `synology` |
| `url` | | The web address: `https://192.0.2.20` (TrueNAS, https only), `https://192.0.2.20:5001` (Synology) |
| `user` | | TrueNAS: the user the API key belongs to. Synology: the account lanxang signs in with |
| `name` | | What to call it on Home and in alerts; the address's host name when empty |
| `verify_ssl` | `false` | Check its certificate (leave off for the usual self-signed one) |
| `timeout` | `10` | Seconds to wait |

The API key (TrueNAS) or password (Synology) is the `LANXANG_NAS_PASSWORD` secret.

- **TrueNAS** (24.10 and newer) is read over its JSON-RPC websocket API, the one that replaces the REST API TrueNAS is removing. Make an API key for a user with the read-only admin role. lanxang only uses https: TrueNAS revokes a key sent without encryption.
- **Synology** (DSM 7): DSM only lets administrators read storage, so make an admin account for lanxang, deny it every shared folder and application, and leave two-factor off for it. lanxang signs out after every read.

Home's Storage & RAID card shows each pool or volume (health, how full) and the disks the same way as Proxmox ones (see *Disk health* under `health`). Alerts: one when a pool or volume isn't healthy and one when it is again; disk alerts use the same `health.disk_*` limits. Built from the vendors' API documentation and not yet checked against real hardware - if something reads wrong on yours, please open an issue.

## `ups`

Alerts on a power cut, a low battery, and when power is back, read from a NUT server (Network UPS Tools, TCP 3493). The computer the UPS's USB cable goes into usually runs one: `nut-server` on Linux, or the *network UPS server* option on Synology, QNAP, Unraid and TrueNAS (add lanxang's address to its allowed list). Set it up on **Setup → UPS** or here. lanxang-scan reads it once a minute; only `LIST` commands are sent, so no login is needed.

```yaml
ups:
  enabled: true
  host: 192.168.1.20
  port: 3493
  name: ""          # blank = every UPS that server lists (Synology calls its UPS "ups")
```

The UPS status (charge, time left on battery, load) is shown at the top of **Servers → Uptime**. If the server can't be read, the last known state is kept and the Alerts page shows it under *Watching* - a hiccup reading it never counts as a power change.

## `updates`

Update status, step 1 (see, don't push): which machines have updates and security fixes waiting, when each last
installed anything, which need a restart and which don't update themselves. Shown on **Servers → Updates**
(`/updates`, with a one-line summary on Servers → Overview) and read by `lanxang updates check`, which `lanxang scan` runs at most every `interval_hours`; the
section's **Refresh** checks every machine now. Set it up on **Setup → Updates (Linux machines)** or here. Off by
default. Reading never changes a machine; installing is a separate, opt-in part (below).

```yaml
updates:
  enabled: true
  interval_hours: 6
  security_days: 3
  stale_days: 14
  reboot_days: 7
  hosts:
    - {name: media-server, host: 192.0.2.10, user: lanxang-updates}
    - {name: workstation, host: 192.0.2.11, user: lanxang-updates, port: 2222}
```

| Field | Default | Description |
|---|---|---|
| `enabled` | `false` | Turn it on |
| `interval_hours` | `6` | How often each machine is read. Package lists refresh about daily on the machine itself, so more often adds nothing |
| `security_days` | `3` | Alert when security fixes have waited longer than this (counted from when Lanxang first saw them) |
| `stale_days` | `14` | Alert when nothing was installed for this long while updates are waiting |
| `reboot_days` | `7` | Alert when a restart has been needed for this long (counted from when Lanxang first saw it) |
| `hosts` | `[]` | Linux machines read over SSH: `name`, `host`, `user` (`lanxang-updates`), `port` (`22`), `identity_file` (empty = Lanxang's own key) |

**Sources.** Each machine in `hosts` runs one read-only script, `tools/lanxang-update-status`, over SSH. It works
with apt (Debian, Ubuntu, Raspberry Pi OS, Proxmox VE) and dnf (Fedora, RHEL, Rocky, Alma); other systems show
*not supported*. It reads the package manager's own caches and logs and never refreshes them, so the counts are as
fresh as the machine's own daily refresh. When the `homeassistant:` card is on, Home Assistant is a row too, listing
each available update by name (Core, OS, Supervisor, add-ons, HACS) - no extra setting - and it can install them
from here once you allow it (see *Home Assistant's updates* below). The machine Lanxang runs on
is just another entry pointing at its own address (inside Docker Lanxang can't see the host's packages).

**Setting up a machine.** Lanxang signs in with its own key, `inventory/updates_ed25519`, made on first use; the
Setup card shows the exact lines for it. On each machine, as root:

1. Make an unprivileged user just for this (recommended - the script needs no root):
   `useradd --system --create-home --shell /bin/sh lanxang-updates` (sshd runs the forced command through the
   user's shell, so it can't be `nologin`)
2. Install the script of the Lanxang version you run (the Setup card shows this line with the right one):
   `curl -fsSL https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v2.10.0/tools/lanxang-update-status | sudo install -m 755 /dev/stdin /usr/local/bin/lanxang-update-status`
3. Add Lanxang's key to `~lanxang-updates/.ssh/authorized_keys` (mode 600, owned by that user), pinned to the script
   with a forced command, so the key can run nothing else - no shell, no forwarding:
   ```
   command="/usr/local/bin/lanxang-update-status",restrict ssh-ed25519 AAAA... lanxang-updates
   ```
4. Add the machine on the Setup card and press **Test**: it shows what the script returned.

**Drives of a Linux machine.** Reading a drive's health needs root, which Lanxang's read-only key doesn't have. So
this part is separate and off until you turn it on per machine: tick **Also show its drives** in *Add a machine* (or
*Set it up again*), or run this on a machine that is already set up:

```
curl -fsSL https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v2.10.0/tools/lanxang-updates-setup.sh | sudo sh -s -- --drives
```

It installs `smartmontools` if it is missing, `/usr/local/sbin/lanxang-drives` and a systemd timer that runs it every 15
minutes. The script takes no input and changes nothing: it reads the drives, Linux software RAID and ZFS, and writes the
answer to a file only Lanxang's user can read. Lanxang fetches that file at each scan with the key it already has. Sleeping
drives are not woken; they keep their last known numbers. A Proxmox server that Lanxang already reads through its API
isn't read twice. The disk alerts under `health` cover these drives too, with one more when connection errors go up
(usually a cable or slot, at most once a day), and one when an array or pool is degraded, gets worse or disappears (one you removed on purpose is forgotten after a week). Turn it off with
`--remove-drives` in the same command.

The script also reports the machine's graphics cards, their memory and RAM, so Setup's AI assistant card can suggest
a model that fits. A machine set up earlier needs the script installed again (same command as step 2); until then
Setup asks you to choose the memory yourself.

A machine's host key is learned on the first check (`inventory/updates_known_hosts`); a changed key afterwards makes
the check fail instead of connecting. To use your own key instead, set `identity_file` (its `.pub` must sit next to
it) and put its public key in the line above.

**What the section shows**: OS, updates waiting, security fixes, when it last installed anything, a *restart* badge
(with the packages that need it), whether automatic updates are on (*on*, *security only* or *off*: apt's
unattended-upgrades with or without an `-updates` origin; dnf-automatic's timer and `apply_updates`) and when it was
checked. A row turns red when security fixes have waited longer than `security_days`, orange when nothing was
installed for `stale_days` while updates wait; a machine that can't be read shows *couldn't check* with the reason
and keeps its last answer.

**What's waiting** lists each update with the version installed now and the new one, what the package is (its
one-line description), whether it's a security fix - on Fedora and RHEL also the advisory and its severity - and
whether it brings a restart (a kernel, a core library, the GPU driver). Security fixes come first, the most severe on
top. All of it comes from the machine's own package database; `lanxang-update-status` sends it since this version
(`details`), so install the script again to see it - until then the list shows names only.

**Notes.** *Add a note* on a card keeps a line of your own with the machine, such as "game night Fridays - don't
restart" or "check the pools after updates". It shows on the card and in the install plan, so you see it before you
approve. Saved with the machines added on the page; for machines listed in `lanxang.yaml`, set `note:` there.

**Alerts**, once when each starts and once when it clears: security fixes waiting longer than `security_days`
(problem), nothing installed for `stale_days` while updates wait (problem), a restart needed for longer than
`reboot_days` (watch), automatic updates off (watch, one message), and a machine that couldn't be checked two runs in
a row (watch). Chat can answer *Which machines need updates?* (`get_update_status`, read-only), and the daily summary
adds one line, like "Updates: 2 machines waiting (1 with security fixes), 1 needs a restart.", when it has other news.

### Installing updates (setup)

Lanxang can also **install** a machine's updates - only ever after you approve it, and only on machines you set up
for it. Off until a machine has a role. When updates need a restart, Lanxang restarts the machine in its restart
window, only when it is idle, and checks that it came back.

**Installing** (Servers → Updates). Each machine is a card: up to date, updates waiting (and how many are security
fixes), restart needed, or couldn't check. A machine set up for installs with updates waiting shows **Install
updates**, which opens the plan: how many updates, whether a restart will be needed afterwards (a new kernel, a core
system library, the GPU driver, or one already waiting) and what runs. **Approve and install** starts it at once;
**Recent installs** below follows it with the machine's live log, and records who approved it (the auth proxy's
`Remote-User`, or `admin` with the built-in sign-in). An install that hasn't started yet can be cancelled; a running
one is never stopped half-way. When it ends, Lanxang reads the machine's status again and sends one message: done,
done but a restart is needed, or failed with the last lines of the log. lanxang-scan follows jobs once a minute
(`lanxang updates jobs`), so a job carries on when nobody has the page open; one still running after
`install_timeout_minutes` is marked failed (it keeps going on the machine).

**Restarts.** When an install leaves a machine needing a restart (a new kernel, a core library, or one already
waiting), the job waits for the machine's restart window (`apply.window`, or its own; times in `notify.timezone`).
Inside the window Lanxang asks the machine every 5 minutes whether it is busy - an install or backup running, the GPU
working, someone signed in at its screen - and checks the machine's own `idle` rules (`jellyfin_streams`: nobody is
watching; `uptime_green`: the uptime checks pointing at this machine's address are up). When nothing holds it, it
restarts it: one machine at a time, the `lanxang-host` machine last (it waits while any other machine in the
window isn't idle yet). Right before the restart Lanxang notes the
machine's boot id and what runs on it: running containers (Docker, Podman), running Proxmox guests set to start at
boot, mounted disks, failed services, RAID and ZFS pool health and how many GPUs the driver sees. The machine is back
when it answers with a new boot id, and the restart is done when all of that matches again - every container and
guest running, every disk mounted, no new failed service, no RAID or pool newly degraded, every GPU there - and it
runs the newest installed kernel, with its uptime checks up. One message says so. Containers and guests get 10
minutes after it answers to start (the card shows what it's waiting for); anything still missing then, or no answer
after `come_back_minutes` (plus the one minute the restart waits), and the job **needs attention**: Lanxang tells you
what's missing and
restarts no other machine until you press **Mark resolved** on it (installs that need no restart still run). A window
that passes without a safe moment counts as missed; after `missed_nights_alert` of them, one message names what kept
it busy, and it keeps waiting. **Cancel the restart** stops a waiting restart (the updates stay installed). A
`workstation` is never restarted: its install ends "restart needed".

The **Restarts** box on the page shows whether the window is open (or when it opens) and the machines waiting for it.
**Check if they're ready** asks each of them the same "is it idle?" question, changing nothing; when every one is
idle, **Restart all now** opens their window early, for two hours. The same rules hold: one machine at a time, the
Lanxang host last, only while idle, and nothing while a job needs attention. A machine that stays busy goes back to
waiting for its night window, and those two hours don't count as a missed window.

A GPU driver update (NVIDIA) changes the driver's libraries while the old kernel module stays loaded, so nothing new
starts on the GPU until a restart. On servers it therefore installs in the window too, once the machine is idle, and
the restart follows straight away. On a `workstation` it installs at once, with a note to restart soon.

Lanxang tells a restart happened by the machine's boot id, which `lanxang-update-status` reports since this version:
a machine set up with an older script shows "run the setup command again" instead of Install when a restart would
follow.

Per machine, the setup adds a second user, `lanxang-apply`, whose only key (Lanxang's
`inventory/updates_apply_ed25519`) is pinned to one root-owned script, `tools/lanxang-apply`, with one sudo rule for
that script and nothing else. The script accepts only these requests: install updates (in the background, as a
systemd unit, so a dropped connection can't stop it half-way; apt `upgrade --with-new-pkgs`, Proxmox VE
`full-upgrade`, dnf `upgrade`; never stops on a question and keeps your config files), report on an install, say
whether the machine is busy (an install or backup running, the GPU working, someone signed in at the desktop), list
what should come back after a restart (read-only), restart in one minute, and revoke itself. A machine set up before
this version restarts too, but is checked by its answer only - run its setup again for the full check.

```yaml
updates:
  apply:
    enabled: true             # turned on by Setup when a machine gets a role
    window: "03:00-05:00"     # restart window (notify.timezone); overnight like 23:00-02:00 works
  hosts:
    - name: media-server
      host: 192.0.2.10
      apply:
        role: server          # server | proxmox | workstation | lanxang-host
        window: ""            # empty = updates.apply.window
        idle: [jellyfin_streams]   # extra "safe to restart" rules: jellyfin_streams, uptime_green
```

| Field | Default | Description |
|---|---|---|
| `apply.enabled` | `false` | Master switch for installing updates |
| `apply.window` | `03:00-05:00` | When a machine may be restarted after updates (24-hour, local time) |
| `apply.install_timeout_minutes` | `60` | An install still running after this counts as failed |
| `apply.come_back_minutes` | `15` | How long a restarted machine may take to answer again |
| `apply.missed_nights_alert` | `3` | Tell you after this many windows passed without a safe moment to restart |
| `apply.homeassistant` | `false` | Home Assistant's own updates may be installed from Servers → Updates (the card's **Allow installs from Lanxang** sets it) |
| `hosts[].apply.role` | `server` | `server`: install, restart in the window. `proxmox`: the same (Proxmox VE's `full-upgrade`). `workstation`: install only, never restarted. `lanxang-host`: the machine Lanxang runs on, restarted last |
| `hosts[].apply.window` | empty | This machine's own window |
| `hosts[].apply.idle` | `[]` | Extra rules: `jellyfin_streams` (nobody watching), `uptime_green` (its uptime checks are up) |
| `hosts[].note` | empty | Your own note on the machine, shown on its card and in the install plan |

**On each card.** *Open:* links to where you'd look yourself - Home Assistant's own Updates page, Proxmox's web
page (port 8006) on a Proxmox host, Cockpit's software updates (when the port watch sees port 9090 open), and the
machine's page in Lanxang when it's in the device list. A machine that Lanxang restarts shows its window - *Restarts
03:00-05:00 (default) · change* - which opens a small form: its own times (or the default) and the extra rules it
waits for (`jellyfin_streams`, `uptime_green`); saving writes `hosts[].apply.window` and `hosts[].apply.idle`.

**Home Assistant's updates.** With the `homeassistant:` card on, Home Assistant's card can install its own updates
too - add-ons, HACS, Supervisor, Core and the OS - once you press **Allow installs from Lanxang** on it (it sets
`updates.apply.homeassistant`; **Stop installs from Lanxang** turns it off). **Install updates** lists each update
with a tick box; Approve asks Home Assistant to install the ticked ones one at a time (`update.install`, through the
same long-lived access token, which needs to belong to an administrator), with a backup first wherever Home
Assistant offers one, add-ons first and Home Assistant itself last (Supervisor, Core, then the OS). Lanxang follows
each one until Home Assistant shows the new version - Home Assistant restarts itself for Core and OS updates, so a
few minutes without an answer are expected - and gives each 30 minutes. No restart window: Home Assistant restarts
itself. Device firmware that Home Assistant only reports (a version, no install) stays on the list to update
elsewhere.

**Adding a machine** (once). The easiest way is **Servers → Updates → Add a machine**: give it a name and its
address, pick what Lanxang may do there (show updates only, server, Proxmox host, workstation, or the machine Lanxang
runs on), and how it gets in this once - an admin user and password, or a command you paste on the machine yourself.
**Which machine?** at the top fills the name, address, port and role in for you: pick a machine already on the page (to set it up again with the newer status script, or to allow installs), or one Lanxang found on your network - SSH open, or a known server, VM or container; switches, phones, management boards (BMC, iDRAC, iLO) and Home Assistant are left out. Then only the admin user (root works) and its password are left to type. A card's **Set up installs** (or **Set it up again**, for a machine on an older status script) opens the same form filled in for that machine, with a suggested role - *Proxmox host* for the `proxmox.host` machine, *Workstation* for a desktop in the device list, *Server* otherwise.
**Add machine** then runs the fixed steps and shows each one in a log as it happens: is the machine answering, the
setup (with the password), reading its updates with the read-only key, checking the install key can run its one
script and nothing else, saving it. It saves only when every step passed, and its card appears straight away. It is
not a terminal: nothing typed in the form runs on the machine - only `tools/lanxang-updates-setup.sh` does. The
password is used for that one connection and never stored, logged or shown. Machines listed in `lanxang.yaml`
(`updates.hosts`) can't be added from the page: add them there, or move the list out of the file.

**The same from Setup.** On **Setup → Updates**, pick a role, then either:

- paste the command the card shows on the machine, as a user who can sudo - it downloads
  `tools/lanxang-updates-setup.sh`, which installs both scripts, both users and keys and the sudo rule (it installs
  sudo itself where it's missing, such as on Proxmox VE); or
- fill in an admin user and password and press **Set up with password**. Lanxang signs in once, sends its own copies
  of the scripts and runs the same setup. The password goes to ssh and sudo for that one connection only - never on
  a command line, in a file, a log or a message.

Then **Save** and **Test**: Test reads the status and checks that the apply key answers and refuses anything that
isn't one of its requests. **Revoke install rights** removes the second user, its key, the script, its job logs and the sudo
rule (the read-only part stays); when the machine can't be reached, the card shows the command to run there
instead (`... | sudo sh -s -- --remove-apply`).

**Before turning this on**, put a second factor in front of Lanxang's sign-in (for example two-factor in Authelia):
an approval here installs software as root on your machines.

## `security`

LAN watch: `lanxang lan check` looks for a second DHCP server and for something impersonating your router. lanxang-scan runs it after every device scan, and the result shows as the **LAN** tile on the Security tab (Exposure).

```yaml
security:
  dhcp_servers: [192.168.1.5]   # only if something besides the router hands out addresses (Pi-hole, a second router)
```

| Field | Default | Description |
|---|---|---|
| `dhcp_probe` | `true` | Send one DHCP discover per run and list every server that answers. It never asks for or takes an address |
| `dhcp_timeout` | `3.0` | Seconds to wait for answers |
| `dhcp_servers` | `[]` | DHCP servers you expect besides the default gateway |
| `port_watch` | `true` | `lanxang ports check`: alert on newly open ports (below) |
| `snmp_discovery` | `true` | During `lanxang ports check`, send each device online the standard SNMPv3 discovery message (no user name, no password, so never a failed login) to find switches and routers that could show their ports |
| `port_timeout` | `0.5` | Seconds per port connect |
| `extra_ports` | `[]` | Ports to watch besides the ~25 common service ports |

| Finding | Level | What it usually means |
|---|---|---|
| A DHCP server that is neither the gateway nor listed | problem | A router plugged in backwards, a VM or container running DHCP by mistake, or an attacker handing out their own gateway |
| No DHCP server answered two runs in a row (after answering before) | problem | DHCP is down: new devices and renewing ones can't get an address |
| No DHCP server has ever answered | watch | Usually this host's firewall dropping the answers: allow incoming UDP port 68 (on firewalld: `firewall-cmd --add-port=68/udp --permanent`, then `--reload`) |
| The gateway's IP answers from a different MAC than the one learned on the first run | problem | ARP spoofing (a man in the middle), or you replaced the router: run `lanxang lan check --trust-gateway` to accept the new MAC |
| A wired UniFi client using the gateway's IP | problem | Something claiming to be the router (needs `wiring.unifi`) |
| The gateway's MAC also answers for another address | watch | Usually harmless (proxy ARP, a router with two addresses) |
| One IP on two wired UniFi clients | watch | An address conflict, or a recent DHCP reassignment |

Problems send one alert to every `notify:` channel and another when they clear. The ARP checks see what the lanxang host sees; UniFi's client list (when `wiring.unifi` is set) widens that to the rest of the wired network. Hearing DHCP answers needs UDP port 68: the Docker image ships `lanxang-dhcp-python`, an interpreter copy holding only that one permission. Run outside Docker as a normal user, the probe reports that it can't listen and the ARP checks still run.

### Open-port watch

`lanxang ports check` (run by lanxang-scan after every device scan) looks at three things, all read-only:

- **LAN devices:** a plain TCP connect to about 25 common service ports (SSH, telnet, web, file sharing, remote desktop, VNC, databases, camera streams, MQTT, printers) on every device that is online, within your scan subnets. It never sends data or logs in.
- **This host:** sockets listening for other machines (loopback-only ones are left out). Ports the system hands out at random (Linux: 32768-60999) are listed on the device page but never alert: every restart of a program brings new ones.
- **The router:** port forwards and the UPnP switch from the UniFi console when `wiring.unifi` is set, and the standard UPnP port-mapping list that most home routers answer (only the default gateway is asked).

The first run learns what is normal and sends nothing. After that every newly open port sends one alert (risky ones such as telnet, SMB, remote desktop or databases say so), a new port forward or UPnP mapping alerts as "opened to the internet", and UPnP being switched on alerts. A port that closes and opens again later doesn't alert twice. Each device and inside port that a forward reaches is its own alert, so **This is expected** (or Mute) on one covers only that device and port when it opens again. Tailscale asks the router for a new outside port every time it reconnects; those mappings (UDP to port 41641, or named by Tailscale) alert once per device as "Tailscale opened a port to the internet", not on every reconnect. Each device's page lists its open ports; the Security tab (Exposure)'s **Public exposure** tab shows the router's forwards, UPnP and the latest new ports.

### Certificate watch

`lanxang certs check` (run by lanxang-scan, but only once a day) opens a TLS connection to every hostname in your Traefik routes, plus any you list, the same way a browser would, and reads each certificate's expiry date. Nothing is changed and no login is needed. Behind Cloudflare (or any proxy) that is the certificate visitors actually get.

```yaml
security:
  cert_watch: true          # false turns it off
  cert_hosts: []            # more hostnames to check, e.g. a router or NAS with its own certificate
  cert_warn_days: 14        # first alert
  cert_urgent_days: 3       # second, red alert (also sent once it has expired)
  cert_timeout: 5.0
```

One alert per hostname each time things get worse (14 days left, then 3 days or expired), one when a browser would refuse the certificate (wrong name, untrusted issuer), and a "Resolved" once it is renewed. A hostname that can't be reached is only shown, not alerted: outages are the health checks' job. The Posture page's **Public exposure** tab shows days left next to each route, yellow inside the warning window and red when urgent or untrusted. `lanxang certs check --force` checks right away.

### Internet view

`lanxang internet check` (run by lanxang-scan, but only once a day, or sooner when your public IP changes) asks
Shodan's free [InternetDB](https://internetdb.shodan.io) what it last saw on your home's public IP: open ports and
any CVEs it reports for that IP. The IP is the one posture collection already reads, so `posture.enabled` must be on.
No account or key is needed.

**Privacy:** this sends your home IP to Shodan once a day, so it is off until you turn it on (here, or on the Setup
page's **Internet view** card).

```yaml
posture:
  internet_view: true       # off by default
  expected_ports: [80, 443] # open ports that don't alert (port numbers, any protocol)
  internet_view_url: https://internetdb.shodan.io/{ip}
```

Each open port that isn't in `expected_ports` raises one alert ("Port 22 is open to the internet"), cleared with
one more message when Shodan no longer sees it or when you add the port to `expected_ports` (saving the Setup card
rechecks the last answer straight away, without asking Shodan again); each reported CVE raises one alert too. The Security page's **Public exposure** tab shows
**What the internet sees**: each port marked expected or not, the CVEs, the software Shodan detected, and when Shodan was last asked. This is
Shodan's last scan, not a live test: a port you just closed can still show for a while. A failed lookup keeps the
last answer and the open alerts, and so does an empty answer from Shodan after it had data for your IP (shown as
"Shodan has no current data for this IP"); a failed lookup is tried again an hour later rather than the next day.
A new public IP starts from nothing. `lanxang internet check --force`
looks up right away.

The answer also tells the **Services** page which web routes are reachable from outside: a `websecure` route is
"From the internet" when Shodan sees 443 open, "Home network only" when it doesn't. Without Internet view, a route
that no tunnel, router port forward or public connection shows to be public is listed under **Maybe from the
internet** (see the Homepage tile section in the deployment guide for the full rule). Shodan checks the IPv4
address only, so a service reachable over global IPv6 gets no outside evidence.

## `notify`

Where alerts go: new devices, important devices gone offline, VPN/torrent clients disconnected, and sign-ins from new places. Set any number of channels — every one that is set gets each alert, and one failing never stops the others. Check your setup with `lanxang notify test`.

```yaml
notify:
  ntfy:                              # free phone app (ntfy.sh, or your own server)
    url: https://ntfy.sh
    topic: my-homelab-a8f3k2         # pick something hard to guess on the public server
  webhooks:                          # Discord / Slack webhook URLs, or any URL that takes JSON
    - https://discord.com/api/webhooks/123/abc
    - http://homeassistant.local:8123/api/webhook/lanxang
  email:
    host: smtp.example.com
    port: 587
    user: lanxang@example.com
    to: [me@example.com]
  apprise:                           # 100+ more services, see the Apprise wiki
    - tgram://bottoken/ChatID
  signal:                            # signal-cli-rest-api
    url: http://127.0.0.1:8080       # its published port, not the container's name (see below)
    number: "+15551234567"
    recipients: ["+15559876543"]
```

| Channel | Fields | Notes |
|---|---|---|
| `ntfy` | `url`, `topic`, `token` | Markdown messages with a title. `token` (or `LANXANG_NTFY_TOKEN` in `.env`) for a protected server |
| `webhooks` | list of URLs | `discord.com/api/webhooks/...` and `hooks.slack.com/...` get their own format; any other URL gets `{"title", "text", "source": "lanxang"}` as JSON |
| `email` | `host`, `port` (587), `starttls` (true), `user`, `password`, `sender`, `to` | Port 465 uses implicit TLS. Put the password in `.env` as `LANXANG_SMTP_PASSWORD` rather than here |
| `apprise` | list of [Apprise URLs](https://github.com/caronc/apprise/wiki) | Telegram, Pushover, Gotify, Matrix, Teams and more. Needs the `apprise` package — the Docker image has it; with pip, `pip install "lanxang[alerts]"` |
| `signal` | `url`, `number`, `recipients` | Through [signal-cli-rest-api](https://github.com/bbernhard/signal-cli-rest-api). `recipients` can be numbers or group IDs. With Docker Compose, alerts are sent by `lanxang-scan`, which uses the host's own network: publish the port on the host (`127.0.0.1:8080:8080`) and use that address. A container name such as `http://signal-cli:8080` doesn't work there |

Beside the channels: `timezone` (the alert time zone, an IANA name; UTC when empty) for `quiet_hours` and the
summaries, `weekly_summary` (true) and `daily_summary` (`"HH:MM"`, empty = off) - see
[Weekly summary](#weekly-summary) and [Daily summary](#daily-summary).

An alert counts as delivered when at least one channel took it; if every channel fails it stays queued and is retried on the next run.

The first successful run of each source (`lan`, `proxmox`, ...) is a baseline — it never generates new-device alerts by itself. After that, new-device alerts roll up: if one was already sent in the last 24 hours, further new devices are held and folded into the next message instead of each firing its own alert. An important device going quiet (missed the last 2 successful runs of every source) alerts once per episode, not on every scan it stays quiet. 

