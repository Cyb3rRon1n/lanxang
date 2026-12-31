# Changelog

All notable changes to Lanxang. Versions follow [semantic versioning](https://semver.org); the
Docker image is published as `ghcr.io/cyb3rron1n/lanxang:<version>` for every release.

## Unreleased

## 2.10.0 - 2026-12-31

### Added

- Servers shows CPU, memory and system disk for every Linux machine on the Updates page, with their last 24 hours, and
  Trends charts them. Read at every scan with the key Lanxang already has. Machines set up before this version need the
  status script once more: **Set it up again** on the machine's card in Updates, or the setup command with `--drives`.

## 2.9.2 - 2026-12-31

### Changed

- Home and Servers → Uptime open faster: a month of checks is counted from an index.
- On phones the switches (Simple / Detailed, 24 hours / 7 days ...) are taller, so they are easier to hit.

### Fixed

- Linux drives: an array that gets worse after its first alert is reported again, and one that lost more drives than it can
  stand says BROKEN. An array or pool that disappears is reported (after 20 minutes, forgotten after a week).
- Linux drives: alerts of a machine you removed or renamed go away with it; a sleeping USB drive keeps its serial number;
  motherboard RAID holders, multipath drives and arrays that are being grown are read correctly.
- The drives card never says *healthy* while an array on it is degraded.
- A ZFS pool named `cache`, `log` or `spare` shows its failed drives.
- Alert titles for new open ports had stray `**` in them.
- Servers → Updates was wider than a phone's screen.

## 2.9.1 - 2026-12-30

### Changed

- The cabling map keeps the same layout in Simple, Detailed and Ports: every box has the same place and row, so switching
  only changes how much is shown. Boxes on a switch stand in the order of its ports, and the phone list follows the same order.

## 2.9.0 - 2026-12-30

### Added

- The drives picture works for any Linux server, not only Proxmox: temperature, life left, bad sectors, Linux software
  RAID and ZFS pools. Turn it on per machine with **Also show its drives** in *Add a machine*, or with one command. It adds
  a small root timer on that machine that only reads; Lanxang's own login gets no new rights, and sleeping drives stay asleep.
- An alert when a drive's connection errors go up (usually its cable or slot), when a Linux array or pool is degraded, and
  when a disk has 50 or more bad sectors.

### Changed

- A server with a single drive gets a small drives card.

### Fixed

- The update status script no longer prints an awk error on a machine with nothing waiting.

## 2.8.0 - 2026-12-30

### Added

- The cabling map has a third look, **Ports**, for working at the rack: every port on each box where it really sits, every
  cable from the port it is in, and both ends named (*Port 4 ⇄ eno1 · 1G*) with the patch panel port when there is one.
  Pick a device to make its cables stand out. On phones the list names both ends of every cable.

## 2.7.0 - 2026-12-30

### Added

- **Servers starts with what needs a look**: stopped or unhealthy containers, storage from 85% full, failing uptime checks,
  waiting security updates and restarts, each with a link to where you deal with it. One line when all is well.
- **This is expected** on a container you stopped on purpose hides it from that list. It still shows if it crashes or turns
  unhealthy, and *Tell me again* in the container list undoes it.
- Machines on the Updates page that have uptime checks get a card too: how many of their services answer.

### Changed

- Servers is about half as long: small cards, other storage beside the drives picture, and containers, Proxmox guests and
  the raw snapshot folded away. Pick a container's name to ask about it; the Ask button beside each one is gone.


## 2.6.0 - 2026-12-30

### Added

- **Drives picture** on Servers: each Proxmox server's bays with a tile per drive (temperature, life left, colour of its
  pool), how full each pool is and how many more drives can fail before data is lost. A failed drive turns red; one the
  server no longer reports stays in its bay marked *Not seen*. Pick a drive for its model, serial and bad sectors.
- Drag the corner of the box to make it smaller or larger; everything in it scales and the page remembers the size.
- **Change bay order** matches the tiles to your real bays once. Until then they show serial numbers.
- The cabling map links a server to its drives.

## 2.5.0 - 2026-12-30

### Added

- The cabling map has a **Simple / Detailed** switch, and the page remembers your choice. Simple is an icon and a name per
  device, with a speed only where a cable isn't the usual one. Detailed adds what each device is, ports in use, every
  cable's speed and spare cables.
- Pick a device on the map for its switch port, speed and current traffic, with links to its page and ports.
- Access points that join over Wi-Fi (a UniFi mesh) are on the map, on a dashed line to the access point they joined, and
  access points show how many devices are on their Wi-Fi.
- On phones the map is a list you can read, indented the way things are plugged in, instead of a shrunken picture.

### Changed

- Smaller boxes, and cables from one switch share a line instead of running side by side. A row too wide for the screen
  becomes two. Port squares are only in the Panels view now.
- The Cabling page starts with the map or panels: the notes and data sources moved below them.

## 2.4.0 - 2026-12-29

### Changed

- On phones the menu takes half the space it did. The main tabs sit at the bottom of the screen and stay in reach while
  you scroll; the top is one slim bar. A section's pages (Devices, Coverage, Cabling) are under the page title. Chat opens
  from the top bar, so the floating Chat button no longer covers the page. Tablets and computers look the same as before.

## 2.3.2 - 2026-12-29

### Fixed

- The daily AI check-up works again on a small local model (Ollama). It sent the whole environment and every tool, several
  times over, and could run into the time limit every day. It is now one short request that takes seconds. Lanxang itself
  decides what counts as a problem (open alerts, pools and disks that report trouble, storage 85% full or more) and the
  model explains the first three. Claude (`provider: anthropic`) still gets everything.

## 2.3.1 - 2026-12-29

### Changed

- Open ports: numbers that programs on the Lanxang host pick at random no longer alert. Every restart brought new ones,
  and remembering them all could hide a real new port. They are listed on that machine's device page instead.
- A restart you approved on Servers → Updates no longer sets off its own alerts: services on that machine being down and
  its links dropping are expected until it should be back. If it doesn't come back, you hear about that as before.
- Setup opens faster: the config file is read once instead of once per field.

### Fixed

- Setup → Send test goes out from `lanxang-scan`, which sends the real alerts. In Docker the page is on another network,
  so a test could pass while every real alert failed. The Signal example address was one of those: use the published
  port (`http://127.0.0.1:8080`), not the container's name.
- A new open port was reported twice when a device that is gone still had the same address on record.
- An impossibly large device or alert number in a request is answered with "not found" instead of an error.

## 2.3.0 - 2026-12-29

### Changed

- Alerts: what needs you comes first. Each alert shows **Investigate** and **Acknowledge**; muting, "This is expected",
  Ask and your own tool are under **More**. Pausing, quiet hours and the muted list moved below the alerts.
- Triage is gone as a separate page: Devices → *Needs attention* has the same list, now with **Merge into** as well.
  Old links to `/triage` open it.
- A page that can't be built says so in plain words, with what to do. Several pages used to drop the connection.
- Devices and Alerts name their sources in words ("LAN scan, UniFi", "Home Assistant").
- Home opens faster: the week strips for internet and services no longer convert every single check's time, status feeds
  come from the last scan (a feed that is down used to hold the page for 3 seconds), and saved states are read once.
- Removed settings that did nothing: `discovery` and `inventory`. A `lanxang.yaml` that still has them loads as before.
- The README and docs say what update installs do: off until you turn them on for a machine, approved each time.

### Fixed

- Home Assistant: a TV or speaker that is switched off no longer raises "offline in Home Assistant". Integrations such
  as Music Assistant add switches to every player, and those counted as a lost device.
- A local AI model that got stuck writing nonsense stayed stuck: Lanxang asked it again on every pass, which kept the
  damaged copy loaded. It now has Ollama reload the model after a cut-off or timed-out answer, stops a runaway alert
  summary early, and waits 6 hours before retrying a failed daily check-up.
- When the AI model fails three times in a row, the Alerts page and its Setup card say so.
- An alert that no channel would take (ntfy down, no internet for a moment) is kept and sent later, marked with the
  time it is from. Most checks alert once per problem, so until now such a message was lost without a trace.
- Updates: the page and the background job can no longer send the same install twice, and an install whose request
  timed out is followed instead of being called failed while it runs.
- A damaged `settings.yaml` or `secrets.json` is reported and left alone. Saving anything in Setup used to replace it,
  losing every other saved setting.
- "database is locked" could end a LAN scan while the nightly clean-up ran: Lanxang now waits up to 30 seconds.
- Alerts-page updates that fail are logged, and the Updates alerts aren't repeated when the open ones can't be read.

### Security

- The setup commands for update status and installs download the scripts of the release you run, not the newest
  development version: they run as root.
- `inventory/` (passwords, settings, ssh keys) is ignored by git as a whole, and a setup code that was committed with it
  is gone. Only a copy run from a git checkout, before its password was set, could have used that code.
- A machine's address or user that ssh would read as an option is refused.

## 2.2.0 - 2026-12-19

### Added

- Setup → Investigate elsewhere: give Lanxang the address of your own tool (a ticket system, a notes page, an assistant)
  and every open alert and device page gets a button that opens it with the facts filled in. Off until you set it.
- Servers → Updates: a **Restarts** box shows the restart window (open now, or when it opens) and each machine
  waiting for a restart. **Check if they're ready** asks them; when all are idle, **Restart all now** restarts them
  without waiting for the night - one at a time, the Lanxang host last, with the same checks afterwards.
  When only some are idle, it offers to restart just those; the busy ones keep waiting for the night.

### Changed

- AI chat on a local Ollama model is faster: the answer the model writes is kept instead of being written a second
  time, and a short follow-up runs only when the answer suggests a restart, stop or resize. On a small iGPU, the
  15-question `lanxang chat-test` went from 406 s to 231 s, with the same score.
- The chat's Jellyfin plugins lookup lists name, version and status, and gives one plugin's settings when asked by
  name. Every plugin's settings at once was ~17k tokens on a real server, more than a small model's whole context.

### Fixed

- AI chat with Ollama: each reply is capped at 2048 tokens, so a model stuck in a loop stops instead of running until
  the 4-minute request timeout, and a failed chat turn is now logged as well as shown in the browser. Some Ollama
  versions ignore `think: false` for Qwen3 and put the reasoning in the answer; a non-thinking model such as
  `qwen3:4b-instruct-2507-q4_K_M` avoids it.
- lanxang-scan logs a scan job that exits non-zero (its name, exit code and last line) instead of discarding it, so a
  broken check shows in `docker logs lanxang-scan`.
- The database's `-wal` file shrinks back to 16 MB after a checkpoint instead of staying at its largest size.
- Torrent VPN watch: a firewalled torrent client only counts once it has stayed firewalled for 30 minutes. A VPN
  port forward that renews onto a new port leaves qBittorrent firewalled for a moment, which used to add an alert
  every time it happened.

## 2.1.2 - 2026-12-09

### Fixed

- A container you stopped on purpose no longer shows as unhealthy: Docker keeps its last health check after a
  clean stop, and that is now ignored.
- Servers > Updates: the machine Lanxang runs on really restarts last. It used to go first when another machine in
  the window wasn't idle yet; now it waits for them (and says which).
- The `jellyfin_streams` restart rule and Jellyfin sign-ins work with a container-name URL such as
  `http://jellyfin:8096`. `lanxang-scan` uses the host network, where that name doesn't resolve, so the rule always
  said "Jellyfin didn't answer"; Lanxang now uses the port the container publishes on the host.

## 2.1.1 - 2026-12-08

### Fixed

- Servers > Updates: after Home Assistant's updates install, its card shows what's left straight away instead of
  offering the same updates again until the next check. An update Home Assistant already has (put in there since the
  last check) no longer fails the install.

## 2.1.0 - 2026-12-08

### Added
- Servers → Updates: each card links to the machine's own pages - Home Assistant's Updates page, Proxmox, Cockpit's
  software updates, and its Lanxang device page - and shows its restart window (*Restarts 03:00-05:00 · change*)
  with a form to set its own window and the extra rules it waits for.
- Servers → Updates: Home Assistant's own updates install from its card - **Allow installs from Lanxang** once
  (`updates.apply.homeassistant`), then **Install updates**, tick the ones you want and Approve. Home Assistant
  installs them one at a time (a backup first where it offers one, Home Assistant itself last) and Lanxang follows
  each until it shows the new version.
- Servers → Updates: a card's **Set up installs** / **Set it up again** opens Add a machine filled in for that machine (address, port and a suggested role), so only the admin user and password are left to type.
- Servers → Updates: after a restart, Lanxang checks the machine came back **as it was** - the containers and Proxmox guests that ran, disks mounted, no new failed services, RAID and ZFS pools healthy, every GPU, the new kernel running and its uptime checks up. 10 minutes to settle, then *needs attention* with what's missing (which pauses other restarts). `lanxang-apply` gains a read-only `snapshot` request; run a machine's setup again to get it.
- Servers → Updates → Add a machine: **Which machine?** fills in the name, address, port and role from a machine already on the page or one found on your network (SSH open, or a known server, VM or container), so only the admin user and password are left to type.
- Servers → Updates: **What's waiting** shows each update's installed and new version, what it is, whether it's a
  security fix (with the advisory and severity on Fedora/RHEL) and whether it brings a restart - security fixes
  first, the most severe on top. The install plan names the critical and important ones. `lanxang-update-status`
  sends this as `details`; install the script again to see it.
- Servers → Updates: a note of your own per machine (*Add a note*), shown on its card and in the install plan
  (`updates.hosts[].note`).
- Servers → Updates → **Add a machine**: name, address, what Lanxang may do there and how it gets in once (an admin
  password, or a command to paste, with a Copy button). Each setup step shows in a live log - reaching the machine,
  the setup, reading its updates, checking the install key, saving - and the machine is saved only when every step
  passed. Nothing typed runs on the machine; the password is used once and never stored or shown.
- Updates: restart windows. When an approved install leaves a machine needing a restart, Lanxang restarts it in its
  window (`updates.apply.window`, default 03:00-05:00), only when it's idle - no install or backup running, the GPU
  not busy, nobody at its screen, plus optional `jellyfin_streams` and `uptime_green` rules - one machine at a time
  and the Lanxang machine last. It counts the restart done when the machine answers with a new boot id; if it doesn't
  come back within `come_back_minutes`, the job needs attention and no other machine is restarted until you **Mark
  resolved**. Missed windows are counted, with one message after `missed_nights_alert`. A GPU driver update now
  installs in the window, right before the restart. Workstations are still never restarted.
- `lanxang-update-status` reports the boot id (`boot_id`); install the script again before Lanxang restarts a machine.
- Servers → Updates, a page of its own: one card per machine (up to date, updates waiting, security fixes, restart
  needed, couldn't check), what's waiting by name, **Check now**, and - on machines set up for it - **Install
  updates** with a plain-language plan and **Approve and install**. Recent installs show the live log, who approved
  each one and how it ended, with one message at the end. lanxang-scan follows installs every minute. Servers → Overview keeps a one-line Updates summary.
- `lanxang-update-status` reports the waiting packages by name (`packages`); install the script again to see them.
- Updates: the setup for installing updates from Lanxang (the install button, restart windows and checks after a
  restart follow). A machine gets a role on Setup → Updates and is set up once - with the command the card shows, or
  with an admin password used for that one connection. The setup adds a second key pinned to one root-owned script,
  `tools/lanxang-apply`, that can only install updates, report, say whether the machine is busy, restart and revoke
  itself. Test checks both keys; **Revoke install rights** removes it again. `tools/lanxang-updates-setup.sh` sets
  up the read-only part too. New settings: `updates.apply` and `updates.hosts[].apply`.

### Changed
- Home → Host health: a stopped Proxmox guest that isn't set to start at boot is listed as **Off** instead of a
  problem (an old copy kept for a while, a spare). Lanxang reads start-at-boot only for stopped guests, with the
  VM.Audit permission it already needs; when it can't read it, the guest counts as stopped, as before.

### Fixed
- Wired map: a Proxmox (or other VM) host on a UniFi switch port with three or more guests showed as an
  unmanaged switch. Guest MACs no longer count toward that, as on SNMP ports, so the host and its guests show as one box.

## 2.0.0 - 2026-12-06

### Changed (breaking)
- The last of the old Atlas names are gone. Re-running the installer moves an existing install over by itself:
  - The compose project and services are `lanxang` and `lanxang-scan` (were `atlas` / `atlas-scan`). The installer
    stops the old containers, copies the `atlas_data`, `atlas_reports` and `atlas_logs` volumes to `lanxang_*` (the
    old ones are kept until you remove them), moves an install in `~/atlas` to `~/lanxang`, and renames the services
    in a `docker-compose.override.yml` (the old file is kept as `.before-2.0`). Scripts that run
    `docker compose exec atlas ...` need `lanxang` instead.
  - The database is `inventory/lanxang.db`; `atlas.db` is renamed on the first start. Stored event types are now
    `lanxang.*` (were `atlas.*`), renamed once on the first start.
  - Prometheus metrics are `lanxang_*` (were `atlas_*`): update dashboards and alert rules.
  - ntfy messages are tagged `lanxang` and webhook payloads carry `"source": "lanxang"`.
  - The default SNMPv3 user and fleet SSH user are `lanxang`. A switch set up with the old default needs
    `snmp_user: atlas` in its entry, or a new SNMPv3 user on the switch.
  - The sign-in cookie and the browser's saved view settings have new names: sign in again once, and re-pick the
    theme and the chat panel's state.
  - The `atlas.on-demand` container label, `atlas.yaml`, `ATLAS_*` variables and secrets saved under `ATLAS_*`
    names are no longer read; they were kept only for the 1.x move to the new names. Use `lanxang.on-demand`.

### Fixed
- A UniFi console that answers one read with a server error (500/502) or cuts a big reply short is asked once more
  in the same scan, instead of raising "Can't read unifi" that cleared itself on the next scan. A console that fails
  twice is still reported.

## 1.8.1 - 2026-12-06

### Added
- Setup has a Signal card: on/off and how many recipients at a glance, Send test, and Save / Turn off like the other
  alert channels. Before, Signal set in lanxang.yaml didn't show on Setup, so alerts looked switched off.

### Changed
- Tailscale's router port mappings (UDP to port 41641, or named by Tailscale) alert once per device as "Tailscale
  opened a port to the internet", instead of a new alert on every reconnect.

### Fixed
- "This is expected" and Mute on a "New port opened to the internet" alert now work: each device and inside port a
  forward reaches is its own alert with its own key, so the rule covers that one when it opens again. Before, the
  rule matched no message, and later openings to the same device still alerted. Several new forwards in one check
  are now one alert per device and port.

## 1.8.0 - 2026-12-06

### Added
- Every box on the cabling map says what it is under its name: Router, Switch, Wi-Fi access point, Server, or for
  other devices the kind set on the Devices page (Computer, Phone or tablet, TV or streamer, Smart home...). The
  tooltip adds the model. A machine drawn as a server because it reports its ports (Updates) also uses its Devices
  kind, so a laptop says Computer.
- Device types in colour: each cabling map box has a bar down its left edge, an icon and a type chip in its group's
  colour (Network gear, Server, Computer, Phone & TV, Smart home, Other), and a legend above the map counts each
  group; click one to pick those boxes out (the rest fade). The Network page's device tree uses the same chips. Every
  colour has light, dark and high-contrast values, and the type is always in words too. Export SVG keeps the colours.
- The same type colours elsewhere: the Devices page's cards and tiles have a bar in their group's colour, a device's
  page shows its type (and Lanxang's suggestion) as a chip, Triage says what a new device "looks like" as a chip, and
  the cabling port map and patch panel tables put a type icon before each device.
- What is behind a box: under the map, each box with devices behind it (an access point, an unmanaged switch, a
  server's guests) lists them as chips grouped by type, each linked to its device page. Clicking a box with no
  front panel opens its list, so this works on a phone too, where the hover tooltip does not.

### Fixed
- The cabling map shows an access point or switch Lanxang can't read (a mesh Wi-Fi router in bridge mode, found by
  LLDP) on its switch port, with the devices on that port listed behind it. Before, a port with more than three
  devices was taken for a link to another switch and drawn empty. Its ports stay unread, so Setup still offers it.
- A device the inventory names only by its IP takes its UniFi hostname on the cabling map.

## 1.7.0 - 2026-12-02

### Changed
- Tables fit a phone: under 600px wide each row becomes a card with the column names as labels, so nothing is cut
  off on the right. Covers Triage, a device's "Where Lanxang saw it", Uptime (checks, Internet, heartbeats), the
  cabling port map and patch panels, Updates on Servers, the Visitors page, and the discovery tables on Overview.
  Desktop layout is unchanged.
- The Setup page is easier to scan: each integration is one folded row (name, on/off and what it's connected to,
  like "2 switches" or "daily at 08:00"), grouped under Alerts, Your network gear and Extras. Click a row to open its
  form; links such as `/settings#proxmox` open that card. The "What's on your network?" picker folds once you've
  chosen.
- The cabling map fits the screen: it opens with the whole map visible, and has **+**, **−**, **Fit**, **100%** and
  **Full screen** buttons. Drag to move it, Ctrl+wheel (or pinch on a phone or trackpad) zooms at the pointer, and
  `+` / `-` / `0` (fit) work when the map has focus. Clicking a box still opens its panel; **Export SVG** still saves
  the whole map at full size. A port label too long for its square on the map is cut ("IP…"); its tooltip has the
  whole name.

### Added
- **This is expected** on the Alerts page: mark an alert as normal with a one-line reason for 7, 30 or 90 days. It
  stops the messages like Mute (for the alert's device when it has one), the row shows your reason, and the daily
  brief and the chat assistant see "expected, per you on <date>: <reason>". Rules ending within 3 days are flagged
  "ending soon - still expected?"; when one ends, the alert messages again if the problem comes back.
- The cabling map draws a Linux server as one box with each cable on its own port (`eno1`, `eno2`, a bond), the
  changes feed follows each port, and the CSV names it. Re-install the Updates script on the machine to get ports.
- The Cabling page shows a back panel for every server that reports its ports (name, speed and the other end of each
  cable, ports it no longer reports drawn as not seen) and for hand-made boxes; a hand-added port linked to a known
  device joins the map. Panels with no cable start folded.
- Back panels have an in-page editor (**Edit layout**: drag ports or move them with arrow buttons, add gaps, rows
  and hand-added ports linked to a device) and a **New box** button for machines without the Updates script. The
  Cabling page's *Front panels* view is now called *Panels*.
- Setup's AI assistant card has a **Security analyst** switch and a **Which model should I run?** panel: it finds the
  machine that runs your AI (GPU and memory, read over the Updates script, which now reports hardware; re-install it
  to get this), suggests a model that fits, and can download it, test it on your hardware and switch the analyst on.
- An empty chat shows starter questions (only ones the configured tools can answer; one click asks), and alerts,
  devices and containers have a small **Ask** button that fills the chat with a question about that item.
- Each chat reply has a collapsed **How I got this** line listing the lookups the model made (tool, arguments,
  how much came back, or why it failed). Setup's AI card has a **What the AI is told** section showing the chat
  instructions, the tools offered and the security analyst's instructions.
- Chat messages are labelled **You** and **Lanxang**, each reply says which model answered ("via qwen3:8b · on your
  network" or "cloud (Anthropic)"), and waiting shows a "Lanxang is thinking" bubble with a seconds counter in the
  conversation instead of a line under the input.
- **Security analyst (opt-in, `intelligence.analyst`).** Each scan pass's alerts arrive as one plain-English brief
  with a verdict, and the daily summary gets a brief on top. Runs on your own model (Ollama) or Anthropic; any
  failure, or a brief naming something that isn't in the facts it was given, sends the alerts exactly as before. New
  `lanxang notify flush` ends each scan pass.
- **`lanxang analyst test`** rates any model as the security analyst: 20 made-up incidents, graded without an AI
  judge (right call, sticks to facts, catches what matters, stays calm, reliable output, speed), with a score out of
  100 and a rating. Lanxang ships ratings measured on an RTX 4070.
- **`lanxang chat-test`** rates a model for chat: 15 questions about a made-up homelab, asked through the real chat
  instructions and tools (which answer from made-up data, so nothing on your network is touched), graded without an
  AI judge: looks things up, sticks to facts, answers the question, keeps it short, reliable output. The Setup
  panel shows a chat rating beside the analyst one, **Test on my hardware** runs both, and the suggestion goes by the
  weaker of the two, since one model does both jobs. Every model on the shipped list now has a chat rating
  (docs/hardware.md), so on a 12 GB card the suggestion moves from `llama3.1:8b` to `qwen3:14b`; `gemma3:12b` is
  Not suited for chat (no tool calling in Ollama).
- A GitHub link at the foot of the sidebar opens the project page in a new tab; hovering it shows the running
  version.
- Update status (step 1, read-only): a new **Updates** section on the Hosts page shows, per machine, the updates and
  security fixes waiting, when it last installed anything, whether it needs a restart and whether it updates itself,
  with a Refresh button. Linux machines (apt and dnf) are read over SSH by one small script,
  `tools/lanxang-update-status`, that Lanxang's own key is pinned to with a forced command and that needs no root;
  Home Assistant's updates show too when its card is on. Alerts when security fixes wait longer than
  `updates.security_days`, nothing was installed for `updates.stale_days`, a restart has been needed for
  `updates.reboot_days`, automatic updates are off, or a machine can't be checked twice in a row. Set up on
  **Setup → Updates** (lists the machines, shows the exact `authorized_keys` line and install command, read-only
  Test) or under `updates:`; `lanxang updates check`; read-only chat tool `get_update_status`; one daily-summary line.
  The image now includes the OpenSSH client.

### Fixed
- Services no longer calls a route home-only just because its Traefik entrypoint isn't named `tunnel`: a service
  behind a forwarded port 443 showed as "Home network only". A route is now "From the internet" when a tunnel,
  Internet view, a router port forward or public connections to 80/443 show it; a route Lanxang has no evidence for
  either way goes under a new **Maybe from the internet** lane that says how to check; "Home network only" now needs
  evidence (a current Internet view answer, or the UniFi console's full forward list for a published port). Home's
  "public routes" counts the same routes (plus "N can't tell yet"), as do the Security page's strip and diagram,
  the Exposure tab and the chat's `get_posture` (home-only routes left out). `/api/summary`'s `routes` now counts
  routes that may be public (reachable + can't tell yet), with new `routes_internet` and `routes_unknown`. The
  Services copy no longer assumes Cloudflare, CrowdSec or Authelia; the login badge names Authelia only when
  `posture.auth_middleware` is Authelia.
- The chat's `get_posture` listed no routes as unprotected; it now lists every route without a login in front.
- Activity reaches back again: host samples (one per scan) no longer fill the page's 300-event window, and they sit
  with the routine scans instead of under **Important**. The chat's `get_recent_events` and `lanxang history` leave
  them out too. Activity and Home's Recent activity no longer print
  internal source names (`HostSample`, `ProxmoxScan`).
- Exposure: "Via VPN" is purple, no longer a second green next to "Inbound". A lane whose collector is quiet says
  "last reading 2 h ago", "last reading failed", or (no reading at all) "last traffic seen 2 h ago" instead of "no
  recent data" over numbers it still shows. The
  Ingress and VPN egress tiles, cloudflared ("tunnel") and gluetun ("VPN gateway") carry plain-word subtitles, and
  the "1 hour" window is now "Last 60 min" so it can't be mistaken for "This hour".
- Trends' storage "full in" date is worked out from all the stored history (30 days), whatever window is shown, and
  needs at least 3 days of it and a rise of a point or more; before that it says "not enough history yet" instead of
  projecting a date from a few hours.
- Home's "Since you were here" times follow the viewer's own time zone on a first visit too (they were UTC until the
  browser had reported its zone).
- Home's Security trends card says "No traffic counted yet" in one line instead of a whole empty-state block.
- Services: a machine that stopped answering shows the same orange "!" under Other machines as in the device tree
  (it was a red cross there), and kinds read "Computer", "Container host", "Virtual machine" instead of internal
  codes (`workstation`, `container-host`, `vm`, `lxc`).
- Overview: the box that also lists Proxmox guests is "Containers and Proxmox guests"; "13 LAN hosts" (which read
  like a different count from Devices) is now "13 watched machines", the `map.hosts` entries, linking to Services'
  Machines list; the raw snapshot folds under "Advanced: raw snapshot".
- Alerts: the mute length follows the button ("Mute this device for [1 day]").
- Coverage: a source with bad days shows its last failure ("last failed Sun 18:45: login timed out") and a "Check
  <source> in Setup" link, not just "N bad days".
- A new device's page shows the same suggestions as the Devices list: the suggested name and kind (filled in only
  while nobody has chosen them, marked "Suggested; Save to keep it"; otherwise shown as "Lanxang suggests: ..."), and the clues line (maker, Wi-Fi, what it says it is). Its
  Merge and Connected-to pickers are sorted by name, show each device's IP, and Merge lists Triage's likely
  duplicate first.

## 1.6.0 - 2026-11-25

### Changed
- An empty `intelligence.model` now means the provider's own default: `claude-opus-5` for anthropic, `qwen3:8b` for
  ollama (it was `claude-opus-5` for both, which Ollama doesn't have).
- Dependencies have upper bounds on their next major version (pydantic, SQLAlchemy, Typer, docker, anthropic), so a
  breaking release can't reach a new image unnoticed.
- The database is set up once per process instead of on every store, which makes pages lighter.
- CI lints with ruff (pyflakes only), caches pip, and builds the Docker image on every pull request.
- The last Atlas names in what Lanxang shows and sends are gone: the new-device alert says "Triage them in Lanxang",
  the default `name` is `lanxang-node`, `lanxang init` suggests `lanxang@pve`, the report is
  `reports/lanxang-report.md`, and web requests identify as `lanxang` / `lanxang-uptime`. Code, comments and docs
  examples use the new name too. Kept on purpose so nothing breaks: the compose project and service names, `atlas.db`,
  `atlas.*` event types and `atlas_*` metrics, the session cookie and browser storage keys, the `atlas` ntfy tag and
  webhook `source`, the `atlas.on-demand` label, and the `atlas` default SNMP and fleet user.

### Security
- Sign-in: parallel wrong passwords can no longer slip past the five-guess limit, and only a few password checks run
  at once.
- `X-Forwarded-For` is believed only from `web.trusted_proxies` (new; default loopback and Docker's networks), so a
  LAN visitor can no longer dodge the limit or lock the admin out by writing the header.
- The setup code is no longer checked once the visitor is over the limit.
- The address to return to after sign-in refuses tabs and line breaks (an open redirect and a header split).
- Connections that stall mid-request are dropped after 30 seconds instead of holding a thread for good.
- A non-ASCII API key, cookie or heartbeat token is rejected instead of dropping the connection.
- `lanxang config` and `lanxang runtime` show passwords, tokens, API keys and webhook URLs as `***`.
- `lanxang init` hides the Proxmox token or password as you type it and saves it to `inventory/secrets.json`
  (mode 600) instead of the readable `lanxang.yaml`.
- The Setup page's Test no longer sends a saved password or token to an address that was just changed: type it again
  to test the new address.

### Fixed
- The installer quotes the host name in `lanxang.yaml`: a host called `on` or `1234` no longer stops Lanxang
  starting.
- One odd reply to an uptime check (an SSH port given as `http://...`) no longer stops the whole pass: that check is
  down, the rest are saved and alerted, and the internet and heartbeat checks still run.
- `lanxang scan` runs the NAS, Home Assistant, Pi-hole/AdGuard, router and summary checks even when LAN scanning is off
  or the LAN scan fails.
- A reading that doesn't come back no longer sends "Resolved" and then the same alert again:
  - disks: a failed SMART or disk-list read;
  - rogue DHCP: a probe error or nobody answering in time;
  - ARP spoofing: the gateway's ARP entry ageing out;
  - cable health: a switch that wasn't read;
  - NAS pools and UPS power cuts: the NAS or UPS server not answering.
- Traefik access-log times are stored as UTC when Traefik runs in a local time zone, so app sign-ins match their
  requests again.
- No "Name lookups work again" after an internet outage that never announced them failing.
- The system resolver check stops at its timeout instead of waiting for a hung lookup.
- A torrent VPN that recovers while muted is no longer announced as "working again" when the mute ends.
- Deployment docs: the reverse-proxy override example names the `atlas` service (it said `lanxang`, which
  adds a new, broken service), and the cron and chat examples use `docker compose exec atlas`, which works whatever
  the containers are called.
- The speed test card labels its low point "Slowest, 30 days" (it counted tests, not days).

## 1.5.2 - 2026-11-21

### Added
- A daily internet speed test (opt-in: `internet.speed_test`, or the Setup tab's *Internet speed test* card):
  download, upload and ping against Cloudflare's public speed test after 04:00 local time, shown on Home with the
  slowest download of the last 30 days. `lanxang internet speed --force` runs one now.
- Home shows the wired devices that moved the most data in the last 24 hours, from the switch port counters the
  cabling map already reads.

### Security
- Every page now tells browsers not to show it inside another site's frame (`X-Frame-Options: DENY`,
  `frame-ancestors 'none'`), so a hidden Approve button can't be placed under a decoy page.
- The built-in sign-in forgets failed attempts once they are older than five minutes, so guesses from many addresses
  can't keep growing its memory.

### Fixed
- The weak Wi-Fi row only suggests 5 GHz when one of the devices is on 2.4 GHz.

## 1.5.1 - 2026-11-20

### Added
- Home shows a row when devices have a weak Wi-Fi signal (-70 dBm or worse, from UniFi or the router): each one's
  signal, band and access point. It is information only and never turns Home amber.

### Changed
- Cable problems name what is plugged into the port: "Link went down and up: Desk PC (core-switch gi5)" in alerts,
  on Home and on the Cabling page.
- Removed `requirements.txt`. Nothing installed from it; `pip install -e .` (or the Docker image) is the way.

### Fixed
- Behind a reverse proxy, the built-in sign-in counted every visitor's wrong passwords as one, so five wrong guesses
  from anyone locked everyone out for five minutes. Requests from a private address now count the address in the
  proxy's `X-Forwarded-For`.
- Home's Services strip missed an outage that crossed midnight (failures split between two days never reached the
  limit on either). A run of failures now counts across midnight and marks both days.

## 1.5.0 - 2026-11-20

A design pass: Home becomes a briefing of what's wrong and what changed since your last visit, Coverage says whether you can trust the device list and how to see more, and Overview and Uptime get trend lines and a status line.

### Changed
- Scan history (each source's runs) is kept for 8 days instead of the last 50 runs, so Coverage can show a week.
- Home is now a briefing, top to bottom: a status line ("1 thing needs a look", with when the last scan ran, and
  "No recent scan" when scans have stopped, "Scans are failing" when every source's latest scan failed, and
  "Couldn't read posture / alerts" instead of all-clear when a part it rests on can't be read), the problems as rows with their buttons (replacing the Needs attention
  table), the getting-started steps, **Since you were here** (what changed since your last visit, newest first, with
  a link to all of it in Activity) beside the Ask Lanxang questions, then vitals with a week of history (devices
  online, internet, services by day, storage, security, power) above the existing cards. The Ad blocking and Smart
  home number tiles are gone; their cards stay.
- Coverage answers "can I trust the device list?": a headline ("33 of 42 devices are seen by two or more sources",
  or "All 12 devices come from one source (LAN scan)"), a card per source with friendly names, its devices, when it
  last ran and a 7-day strip in your time zone (the pill says "ok", "2 bad days", or "failing" with the error), and
  **Ways to see more**: devices that rely on one source, adding a switch (SNMP) or devices with an unknown
  connection, wired or unknown devices (not Proxmox guests) missing from the latest cabling scan (when it is set up), and done rows for "Every known device has been
  seen" and "No device has gone quiet" (gone quiet links to Triage). `/api/coverage` adds `runs`, `counted`,
  `multi`, `total`, `single_source`, `unknown_connection` and `off_map`. Only a source with an ok run this
  week counts, and a source whose latest run failed keeps the headline from reading as all-clear.
- Security trends: the charts have gridlines and x/y values (sizes or counts up the side, times or weekdays along
  the bottom), in your own clock and time zone instead of UTC.
- Overview: each host and Proxmox node meter (CPU, RAM, disk) has the last 24 hours as a small line beside it (and the
  page loads faster: it no longer computes Home's briefing), a short list of counts (containers, Proxmox guests, LAN hosts) links to where each is listed, and the inventory
  dump folds under "Raw snapshot".
- Uptime: a headline over the checks ("All 3 checks up", "1 check down"), counting the built-in Internet check when
  it is on ("Internet down", "Internet and all 3 checks up"). A check with no recent result reads as unknown, never
  as up. The explanation folds under "How checks work".

## 1.4.2 - 2026-11-19

### Changed
- Security page, What the internet sees: also lists the software Shodan detected on your IP (for example
  "nginx 1.18.0").
- Internet view: a failed Shodan lookup is tried again an hour later instead of the next day.
- The chat column beside the page narrows on smaller windows (down to 280 px) so the page keeps room.

### Fixed
- Chat tools: a limit the model sends as text ("lots") falls back to the default instead of failing the tool, and
  alert details are cut to 300 characters so a long one can't crowd out the answer.
- Daily summary: after it was off for more than two days, the next one no longer lists every device that went
  quiet in the meantime as "gone quiet" yesterday; a day with nothing to send no longer records a send time.

## 1.4.1 - 2026-11-19

### Fixed
- Home, Security posture card: with the internet view on, the Internet line now also shows a clean result
  ("No open ports seen") and an IP Shodan has no data for ("Shodan has no data for this IP"), instead of
  leaving the line out, so you can tell a check ran.

## 1.4.0 - 2026-11-19

See what the internet sees on your home IP, ask the local chat about posture, devices, alerts, disks and uptime, and get an optional daily summary of what changed.

### Added
- Optional daily summary: set `notify.daily_summary` to a time like `08:00` (in the alert time zone,
  `notify.timezone`) or use the Setup page's Daily summary card, and once a day Lanxang sends what changed in the
  last 24 hours: new devices, alerts opened or cleared, public routes added or removed, devices gone quiet. Nothing
  is sent on a day without changes.
- Chat can now look things up in the posture data: new tools `get_posture`, `get_devices`, `get_alerts`, `get_disks`,
  `get_uptime` and (with the Internet view on) `get_internet_view`, all read-only and capped to short lists so small
  local models cope. The Security page gains the chip "What can the internet see on my network?".
- Internet view (opt-in): once a day `lanxang internet check` asks Shodan's InternetDB what it sees on your home's
  public IP. An open port you don't expect (`posture.expected_ports`, 80 and 443 by default) or a reported CVE
  alerts; the Security page shows **What the internet sees** and the Home Security posture card a one-line summary.
  Turn it on with `posture.internet_view` or the Setup page's Internet view card — it sends your home IP to Shodan.
  A port's alert clears when Shodan no longer sees it or when you add it to the expected ports (Save on the card
  rechecks at once). A failed lookup, or an empty answer after Shodan had data, keeps the last answer and its
  alerts; a new public IP starts from nothing.

### Fixed
- Activity, with the time zone set to "this browser": days and "×N today" counts now follow the viewer's own day
  (the browser tells Lanxang its zone), so repeats near midnight are no longer counted into the wrong day.
- `tools/screenshots.sh` picks free ports instead of fixed ones, so it runs beside another copy or service.

## 1.3.0 - 2026-11-19

The old Atlas names are gone; re-running the installer moves an older install over.

### Removed
- The old Atlas names, as announced: the `atlas` command, reading `atlas.yaml`, the `ATLAS_*` setting names and
  the `ghcr.io/cyb3rron1n/atlas` image. Fleet checks run `lanxang doctor` on the other nodes.
- The compose file always mounts `lanxang.yaml`; `LANXANG_CONFIG` is no longer used.

### Upgrading
- Re-run the installer: it renames `atlas.yaml` to `lanxang.yaml`, `${ATLAS_…}` references in it and the `ATLAS_*` entries in `.env` to
  `LANXANG_*` (the old file is kept as `.env.before-1.3`). By hand, see Upgrading from atlas in Getting started.
- Until then Lanxang logs a warning that names what it no longer reads. Secrets saved on the Setup page under
  old names still work and are saved under the new ones next time. Data, sign-in and history are unchanged.

## 1.2.0 - 2026-11-19

Preferences: a gear in the top-right header for theme, motion, contrast, time and date, text size, density, start page and a collapsible sidebar, plus an accessibility pass and keyboard shortcuts.

### Added
- A header bar at the top right of every page: a theme button that cycles Light, Dark and System (follows the device), and a gear that opens Preferences. On phones both sit in the top bar.
- Preferences, a side panel that applies each change at once and remembers it in this browser: theme, reduced motion (System / On / Off), high contrast, text size (S / M / L), density (Comfortable / Compact), start page (Home, Devices, Alerts, Network map, Servers or Security) and a collapsed, icons-only sidebar.
- The sidebar has a collapse button and line icons for each section; it stays in view while the page scrolls.
- Preferences > Time & date, saved on the server for everyone: a 24-hour or 12-hour clock, the time zone (this browser, UTC or any IANA zone such as America/New_York) and the date format (2026-11-19, 19/11/2026 or 11/19/2026). It applies at once to every page and to alert messages, the test alert and the weekly summary; with "this browser", messages use UTC and say so. Also `display:` in the config file.
- The weekly summary says which week it covers and when it was sent; the test alert says when it was sent.
- Keyboard shortcuts: `g` then `h` Home, `g d` Devices, `g a` Alerts, `g s` Setup; `/` jumps to the page's search or filter box; `?` shows the list (Escape closes it). They do nothing while you type in a field or hold Ctrl, Alt or Cmd, and Preferences > Navigation mentions them.
- A "Skip to content" link, shown when you press Tab on any page.

### Changed
- Status is never shown by colour alone: status dots carry a mark (✓ ok, ! warning, × down, – unknown), alert rows say Problem, Watching or Resolved with an icon, and Exposure's status tiles and problem boxes carry a mark or word too.
- Gold text on light backgrounds is darker, for at least 4.5:1 contrast; high contrast also darkens gold and the warning and problem tints.
- The header bar comes first when you Tab through a page, then the sidebar, then the page.
- Alerts and Services no longer show headings for empty sections: the empty ones share one short line, and Alerts with nothing at all says "All clear".
- Alerts and Uptime use the same friendly times as the rest of the UI ("2 h ago", "yesterday 14:32").
- Activity groups by day in your time zone (or the one chosen in Preferences), not by UTC day.
- A device's "Where Lanxang saw it" table drops the ID column when the ID is just the MAC again.
- The sidebar's "Dark mode" button moved to the header bar; Sign out stays in the sidebar. A saved light or dark choice keeps working.
- Page text sizes are now relative to the browser's text size, so text size and browser zoom scale every page evenly.
- Times older than a week show the date ("2026-10-28") instead of "28 Oct", and Activity's day headings read "Wed 2026-10-28"; device "last seen" times in alerts now name their zone. Uptime's outage list and Visitors' times use the same friendly times as the rest of the UI.

## 1.1.0 - 2026-11-19

A polish release: light mode by default, a consistent look across every page, and friendlier empty pages.
### Changed
- The web UI now opens in light mode whatever the system theme; dark is still one click away in the sidebar and is remembered.
- Every time on Triage, Devices, Coverage, Home and Activity is written the same way and in the viewer's own time zone: "5 min ago", "today 14:32", "yesterday 14:32", "12 Nov". Activity no longer says "Times are UTC".
- The light theme's greys (table headers, tiles, borders, the cabling canvas, the Services lanes) are now jade-tinted instead of blue-grey; dark mode's muted text and sidebar text too.
- Activity's *What changed* list uses the app's line icons instead of emoji, and a run of new devices is one row that opens to list them ("37 new devices").
- Sign-in and first-run setup show the Lanxang logo and name.
- Setup's hints suggest the account name `lanxang` (SNMPv3 user, Proxmox user and token, NAS user); a new switch saved with a blank SNMPv3 user gets `lanxang`. Saved switches and settings keep their names.
- The device page's *Important* box no longer names Signal: alerts go to whichever channels are set up.
- Copy: spaced hyphens in sentences are now em dashes; counts say "1 service", "1 unnamed device", "1 low battery".
- One control system in the web UI: buttons, inputs and selects share one height (36 px), border, radius and a jade focus ring, with primary, secondary and danger (destructive: Turn off, Remove, Merge) buttons, a compact size for table and alert rows, and a clear disabled state. Uptime's, Cabling's and the sign-in page's own button and input styles are gone.
- Every time window and view switch is the same segmented control with the same labels: Activity, Trends and Visitors ("24 hours / 7 days / 30 days"), Exposure ("This hour / 1 hour / 24 hours"), Activity's filters and Cabling's Front panels / Map. URLs and query parameters are unchanged.
- Setup cards line their buttons up along the bottom, in the order Turn off (left), Test, Save. Alerts' Investigate is a button; Cabling's CSV link is "Export CSV".
- Pages with nothing to show yet say why and what fills them, in one shared style (icon, title, one sentence, next step): Home's *Security trends* before any traffic is counted (no empty chart; a zero *New destinations* chart becomes one line), Trends until there are enough samples to draw a line (pointing to a longer window when that one already has history), Visitors while tracking is off, Coverage before the first scan, and Chat while no AI is set up (it links to Setup's AI card). The sidebar's Chat link is hidden while no AI is set up.
- The device page starts with a status line (Online / Gone quiet chip, kind, IP and MAC, last seen, *View on front panel*), lays its fields out in two columns (one on a phone), and shows proper-case choices ("Network gear", "Known", "Wired"); the stored values are unchanged. Merge moved to a *Danger zone* card: no device is picked until you choose one, and Merge asks for a confirmation on the page before it runs (Cancel has focus; Escape closes it).

### Fixed
- Activity rendered an empty page when a saved change event held plain text instead of the usual fields; a row that can't be read is now shown as-is or left out. The demo data writes the real format.
- No more empty gap under the page title on Devices, Triage, Coverage and Cabling (the message line takes no space until it has something to say).
- Devices, the device page, Triage, Coverage, Uptime and Cabling no longer scroll sideways on a phone: inputs fit the screen and wide tables scroll inside their card.
- Uptime's *Add heartbeat* form: the controls are spaced and the name placeholder is no longer cut off.
- Services no longer says "Snapshot . Click…" when the snapshot has no time.

## 1.0.1 - 2026-11-18

### Fixed
- First start on a fresh data volume no longer fails when the web and scan containers create the database tables at the same moment (`table events already exists`); the loser now retries.
- The setup log from `lanxang init` is written to `logs/lanxang-init-<timestamp>.log` (older `atlas-init-*` logs are left alone).
- Setup page text uses em dashes instead of spaced hyphens.

## 1.0.0 - 2026-11-18

### Changed
- **Atlas is now Lanxang** (ລ້ານຊ້າງ, the old Lao kingdom, "land of a million elephants"): a new name, logo,
  colours and typeface (Lexend, shipped with the app - nothing is loaded from an outside font host), and the Lao
  name under the logo. The repo is now github.com/Cyb3rRon1n/lanxang, the docs are at
  cyb3rron1n.github.io/lanxang/ and the image is `ghcr.io/cyb3rron1n/lanxang`. Old repo and docs links redirect.
- **Polish**: Home hides the AI check-up card and the Chat link while no AI is set up; the *Host health* wording;
  card dots and borders now agree on colour; cleaner punctuation; messages name the config file actually in use;
  new light and dark screenshots.

### Upgrading
**Nothing is required** - an existing install keeps working and keeps its data and history. Until 1.2:
- the `atlas` command still works (and prints a one-line notice);
- `atlas.yaml` is still read when there is no `lanxang.yaml`;
- `ATLAS_*` settings still work next to `LANXANG_*` (the new name wins);
- the image is also still published as `ghcr.io/cyb3rron1n/atlas`;
- the compose services keep their names, `atlas` and `atlas-scan`.

To move to the new names when you like: rename `atlas.yaml` to `lanxang.yaml` and set
`LANXANG_CONFIG=lanxang.yaml` in `.env`; rename your `ATLAS_*` variables to `LANXANG_*`; and point the image at
`ghcr.io/cyb3rron1n/lanxang`.

Three things can affect you:
- Alert email subjects now start with "Lanxang:" - update any mail filters.
- A scan interval set only in your host shell (not in `.env` or an override file) no longer reaches the
  container. Put it in `.env`.
- A clone with a hand-pinned pre-1.0 `ATLAS_TAG=0.x` should switch to a 1.0 tag; the new image name has no 0.x
  tags.

### Removed in 1.2 (announcement)
The `atlas` command, the `atlas.yaml` fallback, the `ATLAS_*` setting names and the `ghcr.io/cyb3rron1n/atlas`
image name.

## 0.12.1 - 2026-11-18

### Fixed
- **One problem, one line on Home**: a degraded pool or failing disk was listed twice under *Needs attention*
  (the Storage line and its own alert), so Home said "2 things need a look" for one. Its *Details* now opens the
  alert, which says what to do, instead of Overview.

## 0.12.0 - 2026-11-18

### Added
- **Router DHCP names** (Setup → *OpenWrt router*): every scan reads the names your OpenWrt router's DHCP
  server gave each device, and who is on which Wi-Fi, and links them to devices by MAC - so Devices can tell you
  what an unknown address is. Read-only, through the router's web interface (the one LuCI uses); a router that
  doesn't answer never fails the scan.
- **Home Assistant** (Setup → *Home Assistant*): a *Smart home* tile and card on Home with the devices that
  dropped out (all their sensors, switches, locks... unavailable for hours - TVs and players that are just off
  don't count), low batteries and updates waiting. Alerts when Home Assistant stops answering, a device drops out
  or a battery runs low, and when each is fine again. Also in the weekly summary and `/metrics`. Read-only, with a
  long-lived access token.

## 0.11.2 - 2026-11-18

### Changed
- **No chat panel or "ask" chips while AI is off** (`intelligence.provider: none`, the default): they only led to
  "No AI assistant set up". They come back as soon as an AI is set up in Setup or atlas.yaml.

### Fixed
- **Smaller database**: routine discovery and plugin events (a copy of the system snapshot every scan, read by
  nothing after the latest) are kept 7 days instead of 90 - on a live install they were over half the database.
- **Ready for newer Python**: `datetime.utcnow()` (deprecated, to be removed) replaced everywhere by one helper
  that returns the same naive-UTC time; the test run went from ~600 warnings to none.
- **Browser tab icon**: pages now carry atlas's globe as their icon (inline), so tabs and bookmarks show it and
  browsers stop asking for a missing `/favicon.ico`.

## 0.11.1 - 2026-11-17

### Added
- **What changed** at the top of Alerts → Activity: the last 24 hours or 7 days in plain words - problems that
  started or cleared, one-off findings, new devices, Proxmox guests added or removed, container limits crossed.

### Fixed
- **Proxmox "changes detected" on every scan**: each scan reported the whole cluster (node and every guest) as
  newly added, because it compared against a saved state other atlas-scan commands overwrite. It now compares
  against the previous Proxmox scan, so Activity shows real changes only.
- **Servers → Overview and the AI check-up often saw an empty picture**: each atlas-scan command saves only its
  own part (the map, the Proxmox scan...), and the newest save was read alone. The newest state now fills each
  missing part from the most recent save that has it (container change detection gets the same fix).
- **Devices: Keep / Ignore no longer reload the page**, so the expanded "Show more" list stays open; the row turns
  into a short note. Buttons that still reload keep open lists and the scroll position.

## 0.11.0 - 2026-11-17

### Added
- **TrueNAS and Synology** (Setup → *TrueNAS or Synology*, or *What's on your network?* → NAS): Home's Storage &
  RAID card shows each pool or volume and every disk's health and temperature. Alerts when a pool isn't healthy,
  and the same disk alerts as Proxmox (failing, hot, worn out). TrueNAS 24.10+ over its websocket API with an API
  key; Synology DSM 7 with an admin account. Read-only. Built from the vendors' API docs and not yet checked
  against real hardware.
- **UniFi names and Wi-Fi details on Devices**: every client UniFi knows is linked to its device by MAC. A name
  you gave it in UniFi becomes atlas's suggested name, and the clue line shows the Wi-Fi network, access point,
  band and signal (and a guest network). Uses the existing UniFi connection.
- **Heartbeats** (Servers → Uptime): a backup or cron job pings its own secret address when it finishes
  (`/fail` when it failed). One alert when it doesn't check in on time or reports a failure, one when it's fine
  again.
- **Quiet hours** (Alerts page, or `notify.quiet_hours`): weekly windows, in your time zone, when no messages go
  out - problems still show on the Alerts page, like a scheduled Pause.
- **DNS check** in internet health: a name is looked up each minute (this machine's resolver, or each of
  `internet.dns_servers` - your router, Pi-hole) and shown under Internet on Servers → Uptime; one alert when
  lookups fail while the internet answers, one when they work again.
- **Prometheus `/metrics`**: uptime, internet, DNS, devices, alerts, disks, UPS, heartbeats and Pi-hole numbers
  for Grafana; read with the existing read-only API token.
- **Weekly summary**: Sunday evening, one message on how the week went (internet, services, new devices, alerts,
  heartbeats, disks, UPS) - which also shows atlas is alive. `notify.weekly_summary: false` turns it off.

## 0.10.0 - 2026-11-17

### Added
- **Internet health** on Servers → Uptime and a Home tile: once a minute atlas times a connection to public DNS
  servers (Cloudflare, Google, Quad9; `internet.targets`) and to your router. One alert when the internet drops
  and one when it's back with how long it lasted; the outage list says whether your router answered (so it was
  the provider) or not. Same graphs, uptime % and 30-day history as the uptime checks; no ping, no extra
  privileges. Turn off with `internet.enabled: false`.
- **Pi-hole and AdGuard Home** (Setup → *Pi-hole or AdGuard Home*, or *What's on your network?*): Home shows
  whether ad blocking is on, how many DNS questions were asked and blocked, and the devices that ask the most,
  named from your device list. One alert when blocking stays off (two checks in a row) and one when it's back.
  Pi-hole 6 (password or app password; atlas signs out after every read) and AdGuard Home (username +
  password). Read-only. Checked against real Pi-hole 6 and AdGuard Home v0.107.
- **Disk health from Proxmox**: every Proxmox scan reads each disk's SMART result, life left, temperature and
  bad-sector count. Home's Storage & RAID card sums them per host and lists any disk with a problem. Alerts when
  a disk fails SMART, runs hot (two scans in a row), is nearly worn out, or gains bad sectors; limits under
  `health.disk_*`. Works with the existing PVEAuditor token.

## 0.9.1 - 2026-11-17

### Fixed
- Atlas's own downloads (the IP-owner table, the IP-location file and the MAC maker list) no longer show up on
  the Security page as a new place this host talks to: after a download, its server is marked known.
- The event log and environment snapshots no longer grow forever: snapshots are kept 7 days and events 90 days
  (the newest of each kind is always kept). The tables get indexes, so Home and Overview stay fast.
- *Sign out* now ends every session, so a copied cookie stops working too.
- Two devices with the same name no longer confuse outage grouping or the device clues' *behind ...* place.
- The tests no longer touch the network (mDNS, UPnP, downloads) and run about 15 seconds faster.

## 0.9.0 - 2026-11-16

A new look (side menu, light and dark, Home and Cabling redesigned), clues that say what each new device is,
uptime checks, UPS power alerts, per-port traffic, one alert per outage, and a Setup tab that asks what you own.

### Added
- **Clues for new devices** on Devices and Triage, so you can tell what an IP address is: the maker from its
  MAC address (the IEEE's public list, downloaded monthly into `inventory/oui.csv`; without internet it is
  just left out), a private (randomised) Wi-Fi address, the name it gives itself, where the cabling map saw
  it (switch port, or behind which access point), what it announces about itself over mDNS/Bonjour and
  UPnP ("Living Room TV - Chromecast", "HP LaserJet M404", AirPlay, printing, HomeKit; `scan.discover`, on by
  default), its open ports and when it first appeared. Atlas fills
  in a suggested name and kind - *Espressif smart device*, *Nintendo game console*, *Phone, tablet or
  laptop* - and Keep saves both; change either before keeping.
- **Alerts page**: every problem atlas's checks find, in one place - *Needs action* (problems, which also send
  alerts), *Watching* (page only, e.g. a switch atlas can't read or devices waiting for a name) and *Resolved in
  the last 7 days*, each with a link to investigate. Covers the LAN watch, host health, certificates, cabling
  (cable health, loops, unreadable switches), open ports, important devices offline and the torrent VPN check.
  Problems resolve by themselves when the check stops seeing them; one-off findings (a new open port) after 7
  days. Home's *Needs attention* includes them.
- **Acknowledge, mute and pause** on the Alerts page. *Acknowledge* marks a problem as seen (it sinks down the
  list and leaves Home; a one-off finding is cleared). *Mute* stops messages about one alert, or about its whole
  device, for a day, a week or always - it stays listed. *Pause alerts* (1 hour to a day) holds every message
  during maintenance and shows a banner; *Resume now* ends it. Muted items are listed with *Unmute*. Every check
  asks before sending; if the alert list can't be read, alerts are sent as before.
- **UPS watch** (Setup → UPS): reads a NUT server - nut-server, or a Synology/QNAP/Unraid/TrueNAS network UPS
  server - once a minute. One alert on a power cut (charge and time left), one when the battery runs low, one when
  power is back (with how long it lasted). Status shows on Servers → Uptime.
- **Setup asks what's on your network.** Tick what you have (managed switch, SNMP router/firewall, NAS, UniFi,
  Proxmox, or just an ISP router) and Setup shows only the matching cards; gear atlas already found is ticked for
  you. Nothing is required - atlas works on any network from its own scan.
- **SNMPv2c** for switches, routers and NAS boxes that don't offer v3: a read-only community, kept with the other
  secrets. The card is now *Switches and routers (SNMP)*.
- **Supported hardware** page in the docs: what works today with which gear, and what's coming next.
- **Uptime checks** (Servers → Uptime). Add a web address or `host:port`; atlas tries it every minute. After two
  failures in a row it alerts once ("Media server is down") and again when it's back, with how long it was down.
  The page shows response time over 24 hours and uptime over 24 hours, 7 days and 30 days, and offers your public
  hostnames as one-click checks. `atlas uptime check` runs one pass; the compose file runs it every minute.
- **Fewer, clearer tabs.** Ten top tabs are now six - *Home, Alerts, Network, Servers, Security, Setup* - each
  with its pages as sub-tabs: Alerts · Activity (was History); Devices · Triage · Coverage · Cabling; Overview ·
  Trends (was Hosts); Exposure (was Posture) · Services (was Network) · Visitors (was Access). Every old address
  still works.
- **Traffic per port.** The cabling scan now reads each port's byte counters and works out its average traffic
  since the last scan. Busy cables show on the map (thick orange over half full, red over 80%, with the rate on the
  label), and the Port map gains a 24-hour graph per port. Kept a week; no extra polling.
- **One alert per outage.** When a switch or AP on the cabling map goes offline, the offline devices behind it fold
  under it - one alert and one message ("core-switch is offline - 12 devices behind it unreachable") instead of one
  per device.
- **Atlas finds switches it could read.** Each port check sends devices the standard SNMPv3 discovery message
  (no user, no password) and reads the LLDP capability flags the mapped switches already collect. Devices that
  look like managed switches or routers are suggested on the Cabling page, on their device page and under
  *Found on your network* on the Setup tab's Switches card (**Use** fills in the form, **Don't ask** hides it).
  `security.snmp_discovery` turns the probe off; `wiring.not_managed` lists dismissed addresses.

### Changed
- The chat panel starts closed on every page (open it from *Chat* in the side menu; atlas remembers).
  Devices, Triage and Coverage show times as *5 min ago*, with the exact time on hover. Makers known by
  another name show that name (Shenzhen Intellirocks shows as Govee).
- Line icons instead of emoji on Devices, Activity, Services, Visitors and Cabling, drawn in the theme's colours.
- **Cabling** opens on the switches' front panels (all expanded), with a *Front panels / Map* switch at the top
  and a one-line summary (switches, cables, what to check). Clicking a port shows a panel beside it: what's
  plugged in, speed, traffic now, PoE, VLANs, bundle or standby, and any cable problem in words. Clicking a
  box on the map jumps to its front panel.
- **Home** opens with one plain sentence (*Everything is healthy*, or how many things need a look), a row of
  numbers - devices online, servers healthy, uptime over 7 days, public routes, power or storage - each
  linking to its page, and a *Needs attention* table with how serious each item is and where to fix it.
- **New look**: a side menu with each section's pages listed under it (no second row of tabs), and a light
  theme by default that follows your system's dark mode. A sun / moon button in the side menu switches it and
  remembers your choice. Every page draws its colours from one set of theme tokens; the exported cabling SVG
  keeps the colours you see.
- Clearer errors from the Setup tab's tests and the cabling scan: a switch that doesn't answer, an unknown
  SNMPv3 user, a wrong passphrase or privacy type, and a Proxmox host that's down or refuses the token are each
  explained in plain words instead of net-snmp's or the HTTP library's raw message.

## 0.8.0 - 2026-11-16

### Added
- **Setup tab** on the web page: connect alerts (ntfy, Discord/Slack/webhooks, email), an AI model, managed
  switches (SNMPv3), a UniFi console and Proxmox without editing files. Every card has a Test button (alerts send
  one test message; the AI check only lists models; switches get one SNMP request; UniFi and Proxmox are signed
  in to and read) and Save / Turn off. Saving a switch, UniFi or Proxmox turns that feature on. Values set in
  `atlas.yaml` or `.env` win and show read-only; passwords and keys are stored privately in the data volume and
  never shown again. No restart needed.
- **Getting started checklist** on the Home page: name your devices, turn on alerts, then (optional) map your
  cabling and connect Proxmox. Each step links to where it's done and ticks off by itself; the list disappears
  once the required steps are done.

### Changed
- No AI model is assumed by default (`intelligence.provider` defaults to `none`, as the installer always
  wrote); `atlas doctor` reports it as off instead of an unknown provider. The installer no longer writes the AI
  section unless you choose one, so it can be set on the Setup tab.
- New description everywhere: atlas is a self-hosted watchdog for your home network (devices, cabling, security,
  alerts), not an "AI operations platform". New banner, docs home page and package description to match.

### Fixed
- The one-line installer (`curl ... | bash`) stopped silently after starting the containers, without printing
  the address and setup code: `docker compose` read the rest of the piped script as its input. Atlas itself was
  running fine. The installer now reads the whole script before running anything.

## 0.7.0 - 2026-11-15

### Added
- **PoE at a glance**: each device's front-panel header on the Cabling page lists the ports that can supply PoE
  and how many are powering something, e.g. `PoE: Port 4 (1 powering, 9.6 W of 30 W)`.
- **Device pages link to the wired map**: a switch, gateway or access point shows its model and a link that opens
  its front panel on the Cabling page; other wired devices link to where they plug in.
- **Spanning tree, link bundles and VLANs** on the cabling map: a spare cable that spanning tree blocks shows as
  standby (a note, not a warning); cables that all carry traffic are flagged as a loop risk and alerted once; LACP
  bundles draw as one labelled bundle; port tooltips show VLANs, with a VLAN picker when there's more than one. The
  switch model shows next to its name. Standard MIBs, plus UniFi's own port data.
- **Certificate watch** (`atlas certs check`, run daily by atlas-scan): alerts 14 and 3 days before a public
  hostname's TLS certificate expires, when a browser would refuse it, and when it's renewed. Days left show next
  to each route on the Posture page's Public exposure tab. Hostnames come from the Traefik routes plus
  `security.cert_hosts`.
- **Cable health** on the cabling map: CRC/alignment errors growing between scans, duplex mismatches, ports
  linking slower than before and flapping links, from SNMP and UniFi port counters. Problems turn the port red
  and send an alert (plus one when it clears).
- **LAN watch** (`atlas lan check`, run by atlas-scan): alerts on a DHCP server other than your router or
  `security.dhcp_servers`, on DHCP going silent, and on the gateway's IP answering from a new MAC (ARP spoofing).
  Shown as the LAN tile on the Posture page. The Docker image adds `atlas-dhcp-python`, an interpreter copy
  with only the permission to listen on UDP port 68.
- **Open-port watch** (`atlas ports check`, run by atlas-scan): alerts once when a LAN device, this host or the
  router opens a new port - common service ports by TCP connect, listening sockets, UniFi port forwards / UPnP
  switch, and UPnP IGD mappings on other routers. The first run only learns. Device pages list open ports; the
  Posture page shows the router's exposure.
- **PoE on the cabling map:** ⚡ on ports powering a device, capable ports outlined, per-device use and budget,
  PoE faults alert, a nearly used budget is shown, and ports starting/stopping PoE appear as changes. Read from
  SNMP (POWER-ETHERNET-MIB) and the UniFi console.
- **Host health alerts** (`atlas sample`): a sensor near its own temperature limit, memory or disks above 90%,
  crashed or restart-looping containers, and status feeds (e.g. a RAID watchdog) reporting a problem - one alert
  when it starts, one when it clears. Limits under `health:`.

### Changed
- **Asleep containers:** a container that stopped cleanly (exit code 0, e.g. a game room put to sleep by an idle
  timer) or has the label `atlas.on-demand=true` is listed as *Asleep* on the home page, not as a problem;
  `/api/summary` adds `containers_asleep`.
- Posture forgets a container's destinations and "expected" marks after `posture.retention_days` without traffic.
- The README shows the cabling map and switch front panels; the long design history moved from the contributor notes
  to [Design notes](docs/development/design-notes.md).

## 0.6.0 - 2026-11-15

### Added
- Alerts beyond Signal: `notify.ntfy`, `notify.webhooks` (Discord, Slack or plain JSON), `notify.email`
  (SMTP) and `notify.apprise` (100+ services; the Docker image includes Apprise). Every set channel gets
  each alert; one failing never blocks the others. `ATLAS_NTFY_TOKEN` / `ATLAS_SMTP_PASSWORD` can stay in `.env`.
- `atlas notify test` sends a test alert and shows which channels got it.
- New README: install, first steps, privacy (no telemetry), FAQ and troubleshooting on one short page.

## 0.5.1 - 2026-11-14

### Fixed
- Docker page and scans failed with "403 Forbidden" behind the socket proxy: the container list
  reads each container's image tags, so the proxy now also allows read-only image lookups
  (`IMAGES: 1`). Upgrade by running the installer again.

## 0.5.0 - 2026-11-14

### Upgrading from 0.4.x - read first
- **atlas now asks for its own admin password** (`web.auth: builtin`, the default). After the
  upgrade the web page shows a setup screen; the one-time code is in `docker compose logs atlas`.
  Already behind Authelia, Authentik or another auth proxy? Add `web: {auth: proxy}` to
  `atlas.yaml` before upgrading and nothing changes.
- **`docker.sock` is no longer mounted into atlas.** The new compose file adds a read-only Docker
  socket proxy. Copy the new `docker-compose.yml` (or re-run the installer). The chat's
  stop/restart/resize actions need `ATLAS_DOCKER_WRITE=1` in `.env`.
- Homepage widgets on `/api/summary` need the API token header (`atlas auth token`) unless you use
  `web.auth: proxy`.

### Added
- **One-line installer** (`install.sh`): checks Docker, asks four questions, writes `~/atlas`,
  starts atlas and sets the admin password. Re-run to upgrade; `--uninstall` to remove.
- **Built-in sign-in**: scrypt-hashed admin password, signed session cookie, per-client rate limit,
  first-run setup code, read-only API token for dashboards, `atlas auth` commands, `/healthz`.
- **Cabling map** (`/cabling`): port-level wired topology from your switches over SNMPv3 (read-only)
  and, optionally, a UniFi console - front-panel port layouts, patch-panel labels, change history,
  CSV/SVG export, Refresh button.
- **Access page**: a world map of who reaches your public services, sign-ins from Authelia,
  Jellyfin, Audiobookshelf and Kavita, learned normal places and new-place review.
- **Network page**: internet / home-only / background lanes plus the device tree.
- **Trends** as charts from atlas's own host history.
- **Torrent VPN watch**: alerts when a qBittorrent behind gluetun is unreachable, disconnected or
  firewalled.
- Home page redesign: what needs attention, storage, security trends, a daily AI check-up, and a
  docked chat panel.

### Changed
- Docker access goes through a read-only socket proxy by default.
- `ATLAS_BIND` in `.env` opens the web page to the LAN (sign-in makes that safe).
- Example configs, tests and docs use neutral example names and addresses.

### Security
- The web page no longer relies on a proxy for authentication by default; JSON writes need a
  signed-in session, not just a same-origin request.
