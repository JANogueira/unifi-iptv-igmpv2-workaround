# UniFi IPTV: temporary LAN-side IGMPv2 workaround

On affected UniFi gateways, live multicast IPTV can start normally and then freeze after a few minutes when the gateway stops forwarding a channel whose membership was not renewed, typically after around 260 seconds. This workaround sends an IGMPv2 General Query every 125 seconds by default, prompting compatible TV boxes to renew their memberships. It is not tied to a specific IPTV provider. It only sends on the selected **dedicated IPTV LAN**, not on the WAN. It does not fix firmware or help when the multicast stream never reaches the gateway.

## Use a Dedicated IPTV VLAN

Use one timer for all boxes on a dedicated IPTV VLAN. Do not use it on a shared LAN: IGMPv2 queries can put other multicast receivers on that LAN into compatibility mode. The timer also sends while boxes are idle.

**Just testing?** Follow steps 1–3, then stop the pilot. Installation in step 4 is optional. Leave your existing UniFi network and IGMP proxy settings unchanged during the test.

## 1. Copy and Verify the Gateway Files

You need a compatible UniFi OS gateway with Python 3.7 or later, Linux `ip`, systemd and `sha256sum`. Enable [UniFi console SSH](https://help.ui.com/hc/en-us/articles/204909374-Connecting-to-UniFi-with-Debug-Tools-SSH) if needed. Use it only from your LAN; do not expose SSH on the WAN.

The output examples below are excerpts. The bridge (`br123`), IPv4 address (`192.0.2.1`), timestamps, versions and upload path are examples; use the values your gateway reports.

1. **On your computer**, open a terminal and connect with `ssh root@GATEWAY_IP`. Replace `GATEWAY_IP` with the address you use to reach the gateway over SSH.
2. **In the gateway SSH window**, create a temporary upload folder. Leave `XXXXXX` as written; `mktemp` replaces it with a unique suffix. Copy the full path it prints, for example `/tmp/unifi-iptv-igmpv2-pilot.a8K2mQ`.

   ```sh
   mktemp -d /tmp/unifi-iptv-igmpv2-pilot.XXXXXX
   ```

3. **In a second terminal on your computer** (PowerShell on Windows), open the downloaded `igmpv2-workaround` folder. Replace `GATEWAY_IP` with the SSH address and `PILOT_DIR` with the full `/tmp/...` path from the gateway:

   ```text
   scp manage.py udr7_vdf_igmpv2_workaround.py verify_igmpv2_package.py SHA256SUMS root@GATEWAY_IP:PILOT_DIR/
   ```

4. **Back in the gateway SSH window**, replace `PILOT_DIR` with that same full path and verify the upload before running any Python script:

   ```sh
   cd PILOT_DIR && sha256sum --check --strict SHA256SUMS
   ```

   Expected output:

   ```output
   manage.py: OK
   udr7_vdf_igmpv2_workaround.py: OK
   verify_igmpv2_package.py: OK
   ```

Continue only if the command succeeds and reports `OK` for all three scripts. If a file is missing or a hash differs, stop and obtain a fresh copy from the trusted release. The helper, pilot and installed timer also abort on a mismatch. Do not edit scripts or regenerate `SHA256SUMS` to get past a failure. These checks detect changes against the supplied manifest; they do not authenticate a download if the scripts and manifest were both replaced. The JSON settings are intentionally excluded so you can change them.

## 2. Configure

In **UniFi Network → Settings → Networks**, find the **gateway IPv4 address of the dedicated IPTV network**. This is not the TV box's own address or the address you used to SSH in.

In the **gateway SSH window**, stay in the upload folder and run:

```sh
python3 manage.py config
```

1. Enter the IPTV gateway IPv4 address without a subnet suffix such as `/24`.
2. For a fresh configuration, press Enter to accept **125 seconds**. If reusing a configuration with a different interval, type `125` for the initial pilot.
3. Check that the displayed bridge and address belong to the dedicated IPTV network, then type `yes` to save. If the helper can't find a unique match, stop and check the selected network; don't guess the bridge name from the VLAN number.

Example setup transcript:

```output
IPv4 gateway of the dedicated TV-box LAN (UniFi Network > Settings > Networks): 192.0.2.1
Seconds between queries [125]: 125
Selected br123 at 192.0.2.1, every 125 seconds.
Is this the dedicated IPTV LAN? Type yes to save: yes
Saved /tmp/unifi-iptv-igmpv2-pilot.a8K2mQ/vdf-igmpv2.json. Keep this file private.
```

Before starting the pilot, run:

```sh
python3 manage.py doctor
```

Expected output if all checks pass:

```output
Python: 3.13.5; systemd: 257
SHA-256: all scripts match the manifest.
Saved IPTV bridge: br123 (192.0.2.1)
Query interval: 125 seconds
Bridge and source address verified. No query sent or settings changed.
```

Continue only if `doctor` verifies the package, bridge and source address. It checks Python, the running systemd manager, `sha256sum` and the saved settings without sending a query or starting a timer. It cannot tell whether the network is dedicated to IPTV.

The helper saves `vdf-igmpv2.json` in the upload folder. Keep a private copy on your computer before rebooting or deleting the upload folder. The [example JSON](udr7_vdf_igmpv2_workaround.example.json) is for reference; you don't need to copy or edit it.

| JSON field | How it's set |
| --- | --- |
| `interface` | The helper finds the Linux bridge that owns the address you enter. On the gateway, `ip -br -4 addr show type bridge` lists bridge names and addresses if you need to double-check. |
| `source_ipv4` | The TV-box LAN gateway address, without a subnet suffix such as `/24`. |
| `interval_seconds` | Seconds between queries. Start at 125. The helper accepts whole numbers greater than 10; test playback again if you change this. |

## 3. Pilot It Without Installing

The pilot uses a temporary timer. It keeps running if you disconnect SSH, but does not restart after a reboot. It does not install the system-wide command.

1. **On the gateway**, from the upload folder, start the pilot:

   ```sh
   python3 manage.py pilot
   ```

   Expected startup output:

   ```output
   Running timer as unit: vdf-igmpv2-trial.timer
   Will run service as unit: vdf-igmpv2-trial.service
   Pilot started. Use python3 manage.py status to check for successful sends.
   ```

2. Wait about **10 seconds**, then check the timer and sender:

   ```sh
   python3 manage.py status
   ```

   Example status after the first send:

   ```output
   Workaround: temporary pilot
   Saved IPTV bridge: br123 (192.0.2.1)
   Query interval: 125 seconds

   Schedule (see NEXT):
   NEXT                            LEFT      LAST                            PASSED  UNIT                   ACTIVATES
   Mon 2026-01-05 12:02:10 UTC      2min      Mon 2026-01-05 12:00:05 UTC      5s ago  vdf-igmpv2-trial.timer vdf-igmpv2-trial.service

   1 timers listed.

   Last successful send in the recent log: 2026-01-05T12:00:05+00:00 gateway sh[1234]: Sent IGMPv2 General Query on br123
   ```

   Look for a next run and a **successful send logged after this pilot started** on the selected IPTV bridge. A next run alone does not confirm a send, and a send log does not confirm that the TV box received it. If the first send is not logged yet, check again after a few seconds. If the timer has no next run, no new send is logged, or you see **Sender FAILED**, don't start the playback test. Check the sender log and stop the pilot.

3. **On the TV box**, switch to a live channel that previously froze. Start timing as you tune and watch for **10 minutes** without pausing, rewinding or changing channels. If it freezes, record the elapsed time. If it passes, repeat on a few other live channels before considering installation.
4. **Back on the gateway**, run `status` again at the end of the test (or when playback freezes) to see whether further queries were sent. Stop the pilot even if the test failed:

   ```sh
   python3 manage.py status
   python3 manage.py stop-pilot
   ```

   `stop-pilot` may return without printing anything. Run `python3 manage.py status` again to confirm it stopped. Expected lines:

   ```output
   0 timers listed.

   The sender service is not currently loaded. Check the log for previous sends.
   ```

   Earlier sends may still appear in the log. Stopping leaves the saved JSON in place and does not change UniFi settings. If playback still freezes, do not install.

## 4. Install for Startup After Reboot

Only if you want the workaround to run at startup, first verify playback on several channels and stop the pilot. Then run this from the same upload folder on the gateway:

```sh
python3 manage.py install
```

Type `yes` when prompted. The helper saves the installed files under `/data/unifi-iptv-igmpv2`, enables a timer in `/etc/systemd/system`, and adds the `unifi-iptv-igmpv2` command under `/usr/local/bin`. It won't overwrite an existing installation or launcher. Example confirmation:

```output
Install for startup at boot on br123, every 125 seconds.
Did the pilot pass? Type yes to install: yes
...
Installed. Wait 30 seconds, then run unifi-iptv-igmpv2 status.
```

After about 30 seconds, check the timer and recent sends:

```sh
unifi-iptv-igmpv2 status
```

Expected lines for an installation that is enabled and has sent its first query:

```output
Workaround: installed
Saved IPTV bridge: br123 (192.0.2.1)
Query interval: 125 seconds
...
1 timers listed.

Startup at boot:
UNIT FILE                STATE   PRESET
unifi-iptv-igmpv2.timer  enabled enabled
...
Last successful send in the recent log: 2026-01-05T12:00:30+00:00 gateway env[2345]: Sent IGMPv2 General Query on br123
```

Check that `NEXT` is populated and the successful-send timestamp advances on a later run. `enabled` confirms boot configuration, not that startup has been tested after a reboot.

Once verified, you can remove the uploaded copies from the temporary folder. Run these commands as root from any directory:

| Command | What it does |
| --- | --- |
| `unifi-iptv-igmpv2 config` | Change the IPTV LAN gateway or interval without reinstalling. Press Enter to keep a value; confirm before saving. An active timer resumes with the new settings; a stopped timer stays stopped. |
| `unifi-iptv-igmpv2 doctor` | Run the same read-only checks against the installed scripts and settings. |
| `unifi-iptv-igmpv2 status` | Show the saved bridge and interval, next scheduled send, boot enablement, sender result and recent journal. If there is no next send, the timer is not currently scheduled. |
| `unifi-iptv-igmpv2 stop` | Stop the installed timer and sender for this boot. It keeps the configuration and does not disable startup at boot, so the workaround can resume after reboot if its timer is enabled. Use `stop-pilot` instead for a temporary pilot. |
| `unifi-iptv-igmpv2 restart` | Check the saved bridge and address, then start or restart only the workaround timer. Use this to resume after `stop` without rebooting or restarting UniFi's IGMP proxy. |

If the short command isn't found, use `/usr/local/bin/unifi-iptv-igmpv2 status` (or the same full path with another action). This is not a UniFi-managed installation. Check `status` after a planned reboot or firmware update: the launcher, units or Python may not survive. If only the launcher is missing, you can run the same actions with `python3 /data/unifi-iptv-igmpv2/manage.py`. Don't reinstall over existing files to work around an error.

## 5. Uninstall

Run this on the gateway and type `yes` to confirm. Save a private backup of your JSON first if you want to reuse it.

```sh
unifi-iptv-igmpv2 uninstall
```

Expected confirmation:

```output
Uninstalled. The pilot is managed separately with stop-pilot.
```

The helper stops and disables its timer and removes its launcher and managed files. If an install stopped partway through or the installed command fails its integrity check, verify a clean upload of the same release as in step 1, then run `python3 manage.py uninstall` from that folder instead. Uninstalling doesn't change VLAN, IGMP proxy, routing or firewall settings. The original freeze can return after the boxes leave IGMPv2 compatibility mode.

## Project Files

Copy all three Python scripts and `SHA256SUMS` to the gateway. Keep them together in the same folder.

### Files in the Download

| File | What it's for |
| --- | --- |
| [`README.md`](README.md) | This guide to configuring, trying, installing and removing the workaround. Keep it on your computer. |
| [`README.html`](README.html) | The same guide in a browser-friendly format. Open it directly on your computer; no web server is needed. |
| [`manage.py`](manage.py) | The script you run. It guides you through configuration, checks the gateway and settings, manages the pilot, and controls the installed workaround. |
| [`udr7_vdf_igmpv2_workaround.py`](udr7_vdf_igmpv2_workaround.py) | The sender. Each time the timer runs it, it checks the configured IPTV bridge and source address, then sends one IGMPv2 General Query. You don't need to run it yourself. |
| [`verify_igmpv2_package.py`](verify_igmpv2_package.py) | The shared integrity checker. The helper and sender use it to reject missing or changed scripts. You don't need to run it yourself. |
| [`SHA256SUMS`](SHA256SUMS) | The expected SHA-256 hashes for all three scripts. Keep this file with the scripts and verify them before running anything. |
| [`udr7_vdf_igmpv2_workaround.example.json`](udr7_vdf_igmpv2_workaround.example.json) | An example showing the three settings: bridge, source IPv4 address and query interval. It's for reference only; the configuration wizard creates your actual settings. |

### Files Created on the Gateway

The helper creates these files on the gateway; you don't need to create them by hand:

| File | What it's for |
| --- | --- |
| `vdf-igmpv2.json` | Your actual settings. Created in the upload folder by `config` and copied to `/data/unifi-iptv-igmpv2/` at installation. Keep it private. |
| `/data/unifi-iptv-igmpv2/.managed-install` | Marks the installation directory as managed by the helper. Leave it in place so the helper can recognize the installation. |
| `/etc/systemd/system/unifi-iptv-igmpv2.service` | Tells systemd how to run the installed sender once. |
| `/etc/systemd/system/unifi-iptv-igmpv2.timer` | Schedules the service at the configured interval and is enabled at boot by the installer. The pilot uses a temporary timer instead. |
| `/usr/local/bin/unifi-iptv-igmpv2` | The launcher that lets you run the installed copy of `manage.py` from any directory. |

## Disclaimer

I built this workaround for my own setup with AI assistance and tested its core functionality there before release. It is provided **as is**, without warranty of any kind. To the extent permitted by applicable law, I am not liable for consequences arising from its use, redistribution or modification.

The source code is publicly available for inspection and audit. AI tools can assist with a review, but they cannot guarantee security, correct operation or compatibility with your setup. You are responsible for reviewing the code before running it and validating it on your own setup with the temporary pilot before installing it.
