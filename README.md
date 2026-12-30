# COTO packet radio node

COTO is a Raspberry Pi OS Lite ARM64 station built around LinBPQ and Dire Wolf. It includes a browser dashboard, radio profiles, modem monitors, Wi-Fi provisioning and recovery, nftables, and optional 44Net access. The version in BUILD is the image release number.

## Source and local build inputs

The private directory contains dashboard and node runtime source and installation defaults. The coto directory contains the base installer and configuration samples. Local station credentials, recovery snapshots, downloaded packages and images stay outside Git. The repository uses an allowlist in .gitignore. Add a rule for new source directories or top-level files when needed.

The image tools currently expect this checkout to be named work, alongside an outputs directory. Run them from the parent directory. The image build requires Python 3.12 with PyYAML 6.0.4, pyfatfs 1.1.0, setuptools 80.10.2 and qrcode 8.2. No system font or Pillow is required. Supply the matching Build 29 inputs from a trusted local build workspace:

- work/raw.img and work/boot.fat
- work/bpq
- work/private/ardopcf, mercury, scope_math.so, xara-arm64.tgz and html.zip

Verify the binary inputs against BUILD_INPUTS.sha256 before building. No deployment key or prebuilt setup password is used.

The themed pages, LinBPQ and Xara share the bundled Black Ops One font at
/coto-relay.ttf. Both authenticated web servers allow browsers to cache it
privately for one day. The generated styles retain the OFL notice. Running
python work/themes.py also puts a copy beside the local HTML previews.

With those inputs in place, run python work/make.py --reconcile to build and
verify the image offline. The script writes the image and checksum to outputs.
Run python work/reconcile.py to verify an existing image offline. Only the
separate python work/reconcile.py --live command contacts the existing node
over SSH and updates its release record after a successful comparison. It requires COTO_HOST, a separately authorized operator key and a verified known-hosts file.

The upstream Xara checkout is maintained separately. To recover the local source modifications, check out commit d4c1ef74196a3e563f07faf44bceb762f8032ea2 from https://github.com/NR5P/xara and apply patches/xara-d4c1ef7.patch from that checkout using git apply. The packaged ARM64 modem binaries are local build inputs.

## First boot

Use only a trusted release. Compare the download SHA-256 before flashing.
For local builds, run the following commands from the checkout's parent after supplying the local inputs.

```sh
mkdir -p outputs
(cd work && sha256sum -c BUILD_INPUTS.sha256)
python work/make.py --reconcile
```

The image uses UTC and the US Wi-Fi regulatory setting. Configure the appropriate regulatory domain before operating elsewhere.
First boot generates a unique setup network, password and hostname. Scan the screen QR, connect to a 2.4 GHz WPA2 network and choose a single hostname. Check the final HTTPS URLs on the Pi. If the chosen name conflicts, use the displayed address and choose a new name in Station settings. Hold B for five seconds to repeat Wi-Fi setup. The default release has no SSH login key.

On the trusted LAN download the public CA at `http://<displayed-ip>/COTO-local.cer`. Verify the **entire** SHA-256 fingerprint against the Pi screen before trusting it. Use the displayed HTTPS URL and username `coto`. The initial password appears on the screen until changed. Keep physical access private and change it immediately. Set the station callsign and grid before enabling radios.

The root-only local signing key stays on the Pi so DHCP changes and renames can retain browser trust. Recovery on a personalized installation keeps that installation's hostname, Wi-Fi trust and local CA. A freshly imaged node needs new trust verification. Do not publish a used card, a backup, or the issuer key.

### Optional 44Net

Station settings starts in Local only mode. Use Register / Manage to obtain a provider assignment, then import the wg-quick .conf attachment or copy the matching Interface and Peer fields manually on trusted Wi-Fi. Keep all three attachments private. Validation does not apply changes. Re-enter the settings after validating or apply directly with the same checks. An ISP address is not a 44Net assignment. Supported input is one IPv4 assignment and one numeric IPv4 endpoint, a private key, peer public key and default AllowedIPs. The importer tolerates a link-local IPv6 address and IPv6 default, ignores DNS and uses IPv4 policy routing. Hooks and additional routes are rejected.

Applying, replacing or reconnecting checks a recent handshake, the interface address and the selected policy route. An unsuccessful change attempts to restore the prior configuration. Test connection does not probe external services. Public status, Telnet, map reporting and peers remain separate settings. Remote administration needs explicit opt-in and separately enrolled credentials. Reimport the phone profile after replacing its endpoint. Use local HTTPS when disabling or changing a tunnel. No provider credentials belong in Git.

The builder verifies the private directory against `runtime_manifest.py`
before generating assets. Keep backups and extra service files outside
that directory. The build and release verifier check archive membership.

The base installer records ownership under /opt/coto before installing
packages. It verifies the complete staged bench before publishing it and
checks it again on retry. Unrelated Dire Wolf and bench installations
still require operator review. Setup writes the installed package names,
architectures and versions to /var/lib/coto-packages.tsv before marking
the installation complete. Live reconciliation compares that baseline
with dpkg, reports changes and exports a separate package inventory.
Missing required packages block release recording.

After clock synchronization, the base installer supplies Dire Wolf and
the firewall tools. With the guard active, setup installs missing nginx,
FFTW, PulseAudio client, socat and iw packages in one APT transaction.
Mercury links the client library even when using ALSA. No sound server
is required.

The Xara dashboard uses the web UI embedded in `/usr/local/bin/xara`.
The pinned local archive retains the separate passive HF tool
`xara-monitor` and its diagnostic script. New images include the modem,
license and upstream README. The sample configs and FFT helper C source
stay in the checkout. The isolated LinBPQ probe and compiled helper ship
with the image.

Scan the PiTFT hotspot code, then scan the setup URL or open
http://192.168.50.1 on the setup network. Select a 2.4 GHz WPA2 network or
enter its name. Check the hidden-network box only for a nonbroadcast SSID.
If NetworkManager reconnects to an older network, setup removes the failed
profile. Hold button B for five seconds to reopen setup.

The display shows the Wi-Fi address while waiting for clock synchronization,
installing packages or waiting to retry. Only a completed installation shows
the dashboard URL. Run `python3 -B test_linkhealth.py` with a POSIX shell
for offline package, retry, onboarding and network recovery tests.

## Build 29 recovery

Keep the existing encrypted backup workflow. The recovery helper still receives
the base64-encoded, decrypted tar.gz on standard input. Do not store decrypted
archives in the checkout or pass credentials on the command line.

- `check` validates the archive against the installed templates, builds the
  application configuration in isolation and tests staged TLS and nginx settings.
- `restore` repeats those checks, then applies the backup on a freshly provisioned
  installation. The default replaces the dashboard login from the backup.
- Add `--keep-dashboard-password` to both actions to leave the current dashboard
  login and optional starter password untouched. The archive can omit those two
  files in this mode. Browser certificates, Telnet accounts and other selected
  state still come from the backup. The radio starts in Network only.

The helper expects the installed Build 29 modules and provisioning scripts together.
WireGuard settings must match the generated COTO configuration, including routing
hooks. Custom configurations and expired or mismatched certificates can fail
preflight. Check the archive before reflashing. The helper never runs archived
commands during validation.

Run `python3 -B test_recovery.py -v` from the checkout with Python 3.11+ and
OpenSSL available. The tests use temporary directories, synthetic backups and
certificates, and simulated service calls. They require no radio, node or deployment
credentials.

## Build 29 firewall

The `inet coto` table drops unmatched input and all forwarded traffic. The node
terminates its own tunnels and relays services locally. The setup hotspot does
not share Internet access. Outbound connections and their replies are allowed,
with the existing 44Net source-address restriction. USB host and serial maintenance
do not use a network exception.

| Ingress | Allowed use |
| --- | --- |
| Loopback | Local LinBPQ, modem, map and proxy connections |
| wlan0 on the provisioned private subnet | SSH and HTTPS with both endpoints on the trusted subnet, IPv4 mDNS and an HTTP redirect to the HTTPS dashboard |
| wlan0 on the setup AP | DHCP broadcasts and renewals, DNS and HTTP at 192.168.50.1 |
| wlan0 uplink | DHCP, IPv6 discovery, multicast membership, network errors and replies to outbound traffic. No extra cellular admin ports |
| wg0 | SSH and HTTPS from 10.77.0.0/24 to 10.77.0.1 |
| wg44 at the assigned address | Public HTTP 80, approved Telnet 8010, certificate-protected HTTPS 443 via redirects, AXUDP 10093/UDP and phone VPN 51820/UDP |

Public status, Telnet and AXUDP still depend on service settings and approved
accounts or peers. Direct connections to the redirect targets are denied.
The guard replaces only its own table atomically, leaving traffic accounting
and NetworkManager tables intact.

First boot loads the guard before enabling SSH when nftables is already present.
Otherwise SSH waits for the clock-gated installer to supply nftables and load the
guard. The setup portal can start during this interval. Subsequent boots order
the guard before network startup. The SSH service requires a successful guard.

For a packet-level regression test use a disposable Linux VM with **no network
adapter**, Python 3.12+, iproute2, nftables, network namespaces and veth support.
Run `python3 -B test_guard.py` as root inside that VM. The test refuses a
connected host and uses two new network namespaces with fake interfaces.
It tests kernel packet delivery and filtering, without starting COTO services
or using station credentials. Include private/meter.py and private/ip-services
alongside private/guard.nft to test uplink byte counts across rule reloads.

## Browser access

On trusted home Wi-Fi, entering the displayed .local name or the Pi's current IPv4 address
in a browser redirects HTTP to the HTTPS dashboard. The redirect drops
paths and queries and accepts only GET and HEAD. Setup hotspot HTTP and
public 44Net status use separate listeners. A new image generates a new
local certificate authority, which a browser may need to trust separately.

Sign in explicitly over HTTPS with the dashboard username and password.
The Pi keeps a revocable session in memory for up to 12 hours. The host-only
session cookie is Secure, HttpOnly and SameSite Strict. Remote access also
requires an enrolled client certificate. Sessions are scoped to the hostname
or IP and, for remote access, the client certificate serial.

Stop Tune before signing out. Sign out revokes that session, including its
terminal and Xara streams, and returns cooperating tabs to the sign-in page.
Other sessions and device enrollments are independent. Sign out separately
at each address. Changing the password invalidates all dashboard sessions.
On shared devices use a private window and close it when finished.

Install both nginx configurations, the sign-in page, session and stream
helpers, systemd units and dashboard assets together. The standard image
setup enables the two sockets. This requires nginx with auth_request.
Verify both listeners with nginx -t and a hardware login before rollout.

Each LAN enrollment link expires independently after ten minutes. A failed
device change rolls back the allowlist and registry on handled errors.
If revocation fails, treat the device as still authorized. Check the service
and retry the revocation. If the registry and allowlist disagree after an
interruption, reconcile them before changing devices.

Run `python3 -B test_recovery.py BrowserAccess` with OpenSSL for isolated
certificate, password, expiry and proxy configuration checks. The TLS tests
use memory buffers. A running nginx and real browser sessions require a
separate integration test.

## Cellular accounting

The five-minute history checkpoint includes WAN counter baselines for the
current boot. A meter restart can recover bytes recorded while it was down
if the kernel counters survived. Reboots and backup restores discard the
old baseline. A lower counter indicates a reset. Bytes lost before a reset
cannot be reconstructed. An interval spanning a network switch counts as
metered if either endpoint is metered. Usage across midnight is apportioned
by elapsed time. Per-service estimates never add to the uplink total.

Run python3 -B test_meter.py for offline accounting and billing tests.

## Station changes and session continuity

Saving the same normalized station or network settings leaves the current edit
token, workers and configuration files alone. The supervisor pauses only affected
ports. Changes to the node callsign or SSID restart Dire Wolf and Xara workers.
A registration change affects Xara only. The modem stays running through edits
to display labels, frequency metadata, packet timing and beacon settings.

LinBPQ still restarts when its rendered port configuration, BBS, Chat or beacon
files change. Those restarts can interrupt terminals even when a modem stays
running. Changing radio hardware on a port with the same rendered configuration
can replace just that worker. Drive-only Xara adjustments retain their live path.

LinBPQ waits for the profile API to publish the service settings before starting.
The COTO host reads one ASCII digit per ingress port from
`/run/coto-profiles/services` (Node 1, BBS 2, Chat 4, default 7).
Changes apply to new service requests without restarting LinBPQ. A missing
policy denies external service requests. Local host applications retain access.

Fresh installs start with every beacon off. Setup keeps an existing UIUtil.cfg.
When station settings are applied, disabled, receive-only, unconfigured, ARQ
and retired ports get an empty message and a zero interval. Profile overrides
remain saved. The beacon grid follows station identity even when the public
map uses GPS coordinates.

Workers check saved USB identities against other enabled profiles, including
different serial aliases for the same device. Bench tests recheck the active
profile and devices before opening the serial port, before taking control of
the lines and before audio playback. If the worker detects a lost interface
during Tune, it cancels Tune before stopping the modem.

The supervisor and each worker reuse one migrated profile snapshot until the
database metadata or Xara availability changes. USB identity checks still run
on every active worker pass. Profile edits and recovery use independent state.
To check the savings on a test Pi, compare profile database opens per process
over 60 seconds with unchanged settings, then save an edit and verify that
each running process reads the new file on its next pass.

The relay refreshes station identity without closing listeners. Disabling public
status leaves Telnet connections open. Disabling Telnet closes its own sessions.
The relay reserves five connections for LinBPQ Telnet and eleven for public
status requests. The public page advertises Telnet only while its listener
is open and LinBPQ reports online. Map reporting and AXUDP use separate
sockets so a failed map binding leaves packet links running. AXUDP matches
the configured IPv4 address and UDP port together for each active neighbor.

Run `python3 -B test_continuity.py -v` with Python 3.11+ for temporary station
fixtures, simulated modem and LinBPQ operations, and a loopback TCP relay test.
The test uses ephemeral local ports and fake UDP transports.

## Local ARDOP startup

Communication ports checks the supervisor snapshot during activation and
confirms both sockets for ARQ modems. An ARDOP restart retries shared capture
so the monitor remains available. The worker publishes a short-lived presence
file while the ARDOP process runs. It is only a retry hint.

The optional LinBPQ source correction is in `patches/linbpq-ardop-ready.patch`.
It applies to the COTO services source for 6.0.26.1 based on
`228047d76f410e13a564fb00787516f69b96ff44`. In a disposable copy of that
source tree, normalize src/ARDOP.c to LF, apply the patch with `git apply`
and run the existing ARM64 build script with its documented dependencies.
The change shortens retries only for local COTO-managed ARDOP ports. Confirm
both socket connections, receive-only behavior and terminal continuity on
hardware before signing a replacement. The original pinned binary retains
its original retry interval. For a new factory image, reconcile the tested
binary hash in BUILD_INPUTS.sha256, coto/build.py and software inventory.

## Mercury shutdown

The optional source patch `patches/mercury-alsa-shutdown.patch` targets
Mercury 1.9.29. Apply it with `git apply` from the unpacked source root,
alongside the existing COTO loopback and DSP changes. It changes only final
ALSA capture and playback cleanup. It drops an active stream before closing
the device, since some shared USB devices reject pause. A failed drop is
still reported. Normal pause, recovery and other audio backends are unchanged.

The image still uses the pinned executable. Before promoting a replacement,
compare matched idle, monitoring and paused CPU samples on the Pi. Repeat
deactivation, cross-port switches, and USB removal. Verify the old process
exits, its devices are released, and the next profile can capture audio.

## Modem launch and testing

The profile editor and activation path validate the saved device selection.
An inactive, disconnected profile can retain its USB pins while you edit other
settings. A pinned profile needs the devices present to change hardware or
switch from receive-only to transmit. Workers recheck device identity on
reconnect. Bench operations keep their own authorization and release checks.

At modem startup, `radios.command` resolves the local endpoint. Serial and TCP
KISS return their bridges immediately. Software modems use `modem_audio` to
resolve capture, playback, effective PTT and serial path once. Receive-only
uses null playback with no automatic keying. VOX uses transmit audio, and
Dire Wolf supports CM108 HID. ARDOP requires RTS and uses a resampling route.
Mercury keeps its gain in its INI. Xara takes native drive and radio options.

The packaged Xara executable matches the local ARM64 Cargo build with
`alsa` and `registered` enabled. The image check pins that executable's hash.
Only enable registered speed for a licensed callsign. Recheck the feature
list and drive socket support when replacing the executable.

Run `python3 -B test_continuity.py ModemLaunch` for fixture-based command,
file, bandwidth and gain checks. Run `node test_scope.cjs` to check the
display markers and polling. HF packet uses 300 baud with 1600 and 1800 Hz
tones. The monitor calculates the default RX filter edges at 1339 and
2061 Hz, centered on 1700 Hz. These are calculated guides. A bench test
is needed to measure the actual audio response.

## Tune supervision

Tune uses the existing radio page and monitor status requests to confirm
browser contact. The worker stops the tone after five seconds without a
renewal, including when the browser disconnects or the API stops responding.
Renewals never extend the 25-second limit. A slow link or suspended browser
can therefore end Tune early. Reload any open radio pages after upgrading.
The continuity tests simulate serial control and playback without hardware.

## Network health

While Wi-Fi has carrier and an IPv4 address, the portal checks the local
routing tables at the existing 30-second handshake check. The dashboard
shows the main IPv4 default on wlan0 and, when wg44 is up and configured,
the 44Net default in table 44077. Present means the route exists. The check
sends no traffic and does not verify Internet reachability. Unknown means
the route query failed or its output could not be read.

Route changes appear in network history. Only loss of Wi-Fi carrier or a
usable IPv4 address starts Wi-Fi recovery. Run python3 -B test_linkhealth.py
for offline route, retry and reboot-guard simulations with mocked commands.

## Receiver setup notes

The note above each waterfall uses the selected audio profile. For the
FTX-1 on HF, start in DATA-U with DATA SHIFT (SSB) at 1,500 Hz, DSP SHIFT
centered and WIDTH at 3,200 Hz. The note describes the audio to pass.
A narrower filter needs verification at both edges. The monitor cannot
read or change the radio controls. Other radios receive generic guidance.

The 300-baud packet configuration uses 1,600 and 1,800 Hz tones. The same
waveform carries the same tuning guidance if used for APRS. The 1,200-baud
FM configuration uses 1,200 and 2,200 Hz. Both have a 1,700 Hz midpoint.
Select FM channel width for the local system independently of Xara's modem
width. A profile name never determines a filter setting.

Run `node --test test_advice.cjs` for the waveform table and tab switching.
Run `python3 -B test_dashboard_offline.py /path/to/firefox` to check the
rendered notes, hostname limit and map comments at two viewport sizes.
The Xara fixture supplies the host markup without starting the modem.

## On-demand receive monitoring

Each active audio port keeps its modem running. The secondary ALSA reader starts
only when the dashboard opens that port's RX snapshot or a packet spectrum
request arrives. Both paths share one reader. Xara uses its native waterfall,
so its secondary reader is needed only for the dashboard waveform.

All four monitors check usage every 30 seconds while visible. They pause
when data saver turns on or the meter becomes unavailable, including when
the reading is at least 35 seconds old. Start stream overrides the current
restriction until the mode changes. A manual pause survives recovery.
Hidden and closed pages stop streaming and polling. Run `node --test test_stream.cjs`
for offline checks of the shared controller.

The monitors clear current readings on stream loss. ARDOP and Mercury use
the worker's LinBPQ connection check. Mercury plots reported S/N over the
last five minutes using the node clock. Run `node test_scope.cjs` and
`python3 -B test_rx_meter.py` for offline display and telemetry checks.

The dashboard keeps the reader active for three seconds after the last file
open. Linux inotify watches the port directory because snapshots are replaced
atomically. Keep nginx file caching disabled for both `/rx/` routes. Any local
tool reading a port's `rx.json` also requests capture. Spectrum requests renew
a separate 1.8-second timeout. Spectrum-only use skips waveform file updates.

Dire Wolf, Mercury and ARDOP request 300 ms batches. Standard draws one row
every 100 ms and Fast every 60 ms. Batching can add about 300 ms of latency.
The browser keeps at most two batches, dropping older rows after a stall.
With bins=512 and raw=1 the response is a JSON line followed by the rows in
order, each with the indicated byte count (512 or zero if FFT is unavailable).
Older clients still receive Base64 JSON. Run node test_scope.cjs with Node
20+ to check timing and synthetic traffic offline.

Run `python3 -B test_rx_meter.py -v` on Linux with Python 3.11+ for offline
observer tests. They use temporary files, synthetic PCM, a fake FFT and private
Unix sockets. No audio device or deployed services are needed. For a controlled
Pi measurement, compare identical RX input with no browser, one dashboard,
Standard and Fast spectrum, multiple viewers, then paused and closed tabs.
Monitor the modem PID, CPU, memory, dropped frames and recorder count without
reading the RX snapshot. After both timeouts expire, expect zero observer
recorders and continuous modem reception.
