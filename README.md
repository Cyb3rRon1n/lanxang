<p align="center">
  <img src="docs/images/brand/social-preview.png" alt="Lanxang - see and secure everything on your home network" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Cyb3rRon1n/lanxang/actions/workflows/ci.yml"><img src="https://github.com/Cyb3rRon1n/lanxang/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/Cyb3rRon1n/lanxang/releases/latest"><img src="https://img.shields.io/github/v/release/Cyb3rRon1n/lanxang" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
</p>

<p align="center">
  📖 <a href="https://cyb3rron1n.github.io/lanxang/">Documentation</a> · <a href="https://cyb3rron1n.github.io/lanxang/getting-started/">Getting started</a> · <a href="https://cyb3rron1n.github.io/lanxang/configuration/">Configuration</a> · <a href="https://cyb3rron1n.github.io/lanxang/roadmap/">Roadmap</a>
</p>

# Lanxang

**Know every device on your home network, what changed, and what needs you — without sending anything to the cloud.**

Lanxang is a self-hosted monitor for homelabs. It finds every machine on your LAN, maps how they're cabled together, watches your Docker containers and Proxmox guests, and tells you when something new shows up or something important goes quiet. Ask it questions in plain language and it answers from what it actually sees, and let it sum up each batch of alerts in plain English, using a local AI model if you like.

It never changes anything on its own. Restarting a container or a VM, or installing updates on a machine you chose to include, is only ever *suggested*, and every action asks you first.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/home-dark.png">
    <img src="docs/images/screenshots/home-light.png" alt="Lanxang home page: a status line saying one thing needs a look, the problem with a Review button, a Getting started checklist, Since you were here with the latest changes, and vitals tiles with a week of history" width="90%">
  </picture>
  <br>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/devices-dark.png">
    <img src="docs/images/screenshots/devices-light.png" alt="Lanxang devices page: two new devices with their maker, Wi-Fi network and access point and a suggested name and type, a printer that went quiet, then the known devices grouped by type" width="90%">
  </picture>
  <br><sub>Home and the devices page, shown with example data.</sub>
</p>

## What it does

- **Device inventory**: every device on the LAN, found without installing anything on them. New ones come with clues - the maker, the name and model they announce, where they're plugged in - and a suggested name; important ones alert you when they drop off.
- **Network and cabling map**: a wired view from the internet down to every switch port, read over SNMP and (optionally) your UniFi console, with your patch panels added by hand. Servers report their own network ports, so each cable is labelled at both ends (`pve1 eno2 ↔ core-switch 14`), and each server gets a back panel you can arrange in the page. The map has a simple and a detailed look, turns into a list on phones, zooms, and exports as SVG.
- **Drives**: each server's drives (Proxmox or any Linux machine) drawn in their bays, with temperature, wear and which pool they're in, and how many more can fail before data is lost.
- **Containers and VMs**: Docker containers, Proxmox and libvirt guests: what's running, what's unhealthy, and restart/stop/resize when you approve it.
- **Alerts where you already look**: ntfy, Discord, Slack, email, any webhook, Signal, or 100+ more services through Apprise. Mark a routine one as **expected** with a reason, and it goes quiet for up to 90 days while the AI assistant knows why.
- **Update status**: which Linux machines (apt or dnf) and Home Assistant have updates or security fixes waiting, when each last updated, and which need a restart. Read over SSH by one small read-only script. If you turn it on for a machine, you can also install its updates from the page: Lanxang shows what will happen and waits for your approval each time.
- **Security posture**: what reaches the internet and what the internet can reach, new sign-in locations, and whether your torrent client is still behind its VPN.
- **Security analyst** (optional): related alerts arrive as one short brief with a verdict - fine, worth a look, or act today - and the daily summary says whether anything needs you. Setup suggests a model that fits your GPU. Every alert title is still listed under it, and if the model is slow or names anything that isn't in your alerts, the alerts go out as before.
- **Chat with your homelab**: "why did Jellyfin stop transcoding?" gets answered from live logs, status and your own notes, using Ollama on your hardware or Claude.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/cabling-map-dark.png">
    <img src="docs/images/screenshots/cabling-map-light.png" alt="Lanxang cabling map: internet, gateway, a switch, an unmanaged desk switch and an access point, with port-to-port labels and link speeds" width="90%">
  </picture>
  <br>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/cabling-ports-dark.png">
    <img src="docs/images/screenshots/cabling-ports-light.png" alt="Port panels for the gateway, the switch, the access point and a server's back panel: which device is on each port, a PoE port powering the access point, and a panel explaining the selected port" width="90%">
  </picture>
  <br><sub>The cabling map and port panels, shown with example data.</sub>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/alerts-dark.png">
    <img src="docs/images/screenshots/alerts-light.png" alt="Lanxang alerts page: a printer that is offline with Investigate, Acknowledge, Mute and This is expected buttons, and a speaker that went quiet marked expected with the reason Unplugged at night to save power" width="90%">
  </picture>
  <br>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/services-dark.png">
    <img src="docs/images/screenshots/services-light.png" alt="Lanxang services page: what is reachable from the internet (behind a login or with the app's own login), what Lanxang can't tell yet, and what stays on the home network" width="90%">
  </picture>
  <br><sub>Alerts, with one marked as expected, and what the internet can reach, shown with example data.</sub>
</p>

## The name

Lanxang (ລ້ານຊ້າງ, *Lan Xang*) is Lao for "a million elephants". It was the name of the Lao kingdom founded by
Fa Ngum in 1353, *Lan Xang Hom Khao*, "the land of a million elephants and the white parasol", which lasted until it
split into three kingdoms in 1707. A million elephants spoke of strength: a kingdom that could field them could
hold its ground.

The name fits what Lanxang does:

- **It starts with LAN**, the network it watches over.
- **A kingdom knows its herd.** Lanxang knows every device on your network: which ones are new, which have gone
  quiet, and where each one is plugged in.
- **An elephant never forgets.** Lanxang keeps the history: what changed and when, when a device was last seen, how
  long an outage lasted, how the week went.
- **A herd watches over its own, calmly.** Lanxang watches and tells you; it never acts on its own, and anything that
  changes your network asks you first.

The elephant in the logo wears a Dok Champa, the frangipani that is the national flower of Laos.

## Install

You need Linux with Docker. One line sets it up in `~/lanxang` and starts it:

```bash
curl -fsSL https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/main/install.sh | bash
```

Prefer to read it first? `curl -fsSLO https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/main/install.sh`, then `less install.sh` and `bash install.sh`.

The installer asks three things (port, whether the whole LAN may open the page, and which AI to use, if any), then prints the address. The first visit asks for a **setup code** to choose the admin password; the installer shows it, and `docker compose logs lanxang` does too.

No Docker? `pip install` works as well; see [Getting started](https://cyb3rron1n.github.io/lanxang/getting-started/).

## First steps

1. **Open the page** and set your password. The Home page shows a *Getting started* list until the next two steps are done.
2. **Name your devices**: Devices → *Needs attention*. Give each new device a name and press Keep, or Ignore it.
3. **Turn on alerts** on the **Setup** tab: ntfy (the quickest), Discord, Slack, any webhook or email. *Send test* checks it before you save.
4. **Add what you have**, also on the Setup tab: tick what's on your network and it shows the matching cards - switches, routers and NAS boxes over SNMP (v3 or v2c), a UniFi console, Proxmox, and an AI model (Ollama or Claude). Each card has a read-only *Test* button. Nothing is required: [Supported hardware](https://cyb3rron1n.github.io/lanxang/hardware/) lists what each adds.

Prefer files? Everything on the Setup tab can also go in `~/lanxang/lanxang.yaml`, and anything set there wins; [Configuration](https://cyb3rron1n.github.io/lanxang/configuration/) has copy-paste examples. Signal and Apprise alerts are set there.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshots/setup-dark.png">
    <img src="docs/images/screenshots/setup-light.png" alt="The Setup tab: What is on your network? with UniFi, Proxmox, NAS and UPS ticked, then cards for ntfy, webhooks and email" width="80%">
  </picture>
  <br><sub>The Setup tab, shown with example data.</sub>
</p>

## Privacy

**No telemetry.** Lanxang never reports usage, crashes or anything else to anyone. It talks only to the things you configure (your Proxmox, switches, AI model and alert channels), plus a few optional downloads that run only when you turn the matching feature on:

- the free DB-IP city database and the iptoasn.com table, for the access and posture pages (lookups then happen on your machine);
- api.ipify.org, to compare your VPN exit address with your home address.

Everything it learns stays in one SQLite file in a Docker volume on your machine.

Chat and the security analyst send what they need (alert text, the names and addresses of the devices involved, access counts) to the AI model you choose: with Ollama that stays on your network, with Anthropic it doesn't.

## Safety

- **Read-only Docker access by default.** Lanxang reaches Docker through a socket proxy that only allows reads. Set `LANXANG_DOCKER_WRITE=1` in `.env` to let it restart and stop containers. That gives it full Docker control, so only do it if you want those buttons.
- **Approval for every change.** Suggested fixes are printed or shown; each step asks before it runs. There is no autonomous mode and no bypass flag.
- **Signed in by default.** The web page has its own password (or hands sign-in to Authelia/Authentik with `web.auth: proxy`). Dashboards such as Homepage use a separate read-only API token.

## FAQ

**Does it need an AI?** No. Inventory, maps, alerts and posture all work without one. The AI only powers chat and the daily check-up.

**Which AI?** A local [Ollama](https://ollama.com) model keeps everything at home (an 8B model on any 8 GB GPU is plenty). Claude is supported for heavier analysis if you have an API key.

**Do I have to install anything on my devices?** No. Discovery uses your router's and switches' own information (ARP, SNMP, LLDP) and the Docker and Proxmox APIs.

**Can it run on a Raspberry Pi?** It's plain Python, so it should, but it's only tested on x86-64 (Ubuntu in CI, Fedora in daily use).

**Can I put it on a dashboard?** Yes: [Homepage tile setup](https://cyb3rron1n.github.io/lanxang/deployment/#as-a-dashboard-tile-homepage).

## Troubleshooting

| Problem | Fix |
|---|---|
| The page doesn't load | From `~/lanxang`: `docker compose ps`, then `docker compose logs lanxang`. By default it only listens on this machine; re-run the installer and choose "anyone on your LAN" to open it up |
| Lost the setup code or password | `docker compose exec lanxang lanxang auth setup-code`, or set a new password with `docker compose exec -it lanxang lanxang auth password` |
| No devices found | Devices are found by `lanxang-scan`, which needs host networking: check `docker compose logs lanxang-scan`, and set `scan.subnets` if your LAN isn't the machine's own subnet |
| Alerts don't arrive | `docker compose exec lanxang lanxang notify test` shows each channel's error |
| Restarting a container fails with "403" | Docker access is read-only; set `LANXANG_DOCKER_WRITE=1` in `.env` and `docker compose up -d` |

## Upgrade and uninstall

Run the installer again to upgrade: it keeps your `.env`, `lanxang.yaml` and data. To remove Lanxang, run `bash install.sh --uninstall`; it asks before deleting your data.

## Learn more

- [Getting started](https://cyb3rron1n.github.io/lanxang/getting-started/), [Configuration](https://cyb3rron1n.github.io/lanxang/configuration/), [CLI reference](https://cyb3rron1n.github.io/lanxang/cli-reference/) and [Deployment](https://cyb3rron1n.github.io/lanxang/deployment/) (reverse proxy, Homepage tile, posture page)
- [Architecture](https://cyb3rron1n.github.io/lanxang/architecture/) and the [Roadmap](https://cyb3rron1n.github.io/lanxang/roadmap/), including what has been tested against real hardware
- [Changelog](CHANGELOG.md)

## Contributing, security, license

Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems privately as described in [SECURITY.md](SECURITY.md). Lanxang is MIT licensed.
