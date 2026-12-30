# Build 29 software updates

Open **Software** on the private dashboard. Opening the panel reads local versions. Only **Check for updates** and an approved download contact the release host. No scheduled internet checks run. A failed or expired catalog leaves installed versions visible and removes update offers. The original developer’s release is informational. Last attempt records a manual check even if the signed catalog is unavailable. Last successful check advances only after verification. Missing release assets, connectivity errors and rejected catalogs have separate messages. A compatible offer requires the exact installed revision, target and a valid signature.

Select **Update** on one component or **Update all compatible**. The approval lists downloads and any reboot requirement. Keep power on. Stop Tune and bench tests and deactivate transmit-capable profiles first. A deferred job requires a fresh approval. Receive-only modem sessions or the terminal may briefly disconnect if their services restart. The worker survives closing the browser. Reopen Software for results. Reboot separately when indicated.

The running WireGuard kernel is inventoried. Kernel, OS, trust key, updater, service definitions and configuration migrations need a separately validated image. A COTO package covers the dashboard and the named runtime files in private/software.py. Custom binaries use content revisions. Hover over an installed version for the complete revision or use the authenticated GET /software-api response. The main dashboard's build number identifies the image series.

## Release operator

The image pins private/release.pub. Only a publisher with the matching private key can produce offers. Protect the signing account and keep a tested secure recovery method for its Windows DPAPI credentials and encrypted key outside the repository and image. Copying the blob alone to a different Windows account is insufficient. Never publish the blob. A fork operating an independent feed must set FEED in private/software.py and supply its own public key before building. In a separate empty publisher directory containing publisher.ps1 and an empty private subdirectory, use PowerShell 7 on Windows with an absolute path outside the checkout.

```powershell
./publisher.ps1 -Initialize -KeyFile $keyPath
```

An existing key or public file blocks initialization. To sign an approved plan, use its matching public file and key. Use a new destination directory every time. Test the signed release in isolation before publication. Signing confers system-level installation authority.

```powershell
./publisher.ps1 -KeyFile $keyPath -Plan $planPath -Destination $newDirectory
```

Example plan with placeholders. Replace the sequence with a strictly increasing integer and expires with a future Unix timestamp within 90 days. Use the full pre-update revision for from. The file path is relative to the plan. Each component may appear once. List only independent releases tested both alone and together. An empty updates array can announce no offers.

```json
{
  "target": "pi-zero-2-w/arm64/trixie/29",
  "sequence": 1,
  "expires": 0,
  "upstream": {"mercury": "upstream version"},
  "updates": [{
    "component": "mercury",
    "from": "full installed SHA-256",
    "version": "tested version",
    "file": "mercury.zip",
    "notes": "Operator-visible changes and interruptions",
    "reboot": false
  }]
}
```

Use flat ZIP files of at most 32 MiB each and 64 MiB unpacked. Only the following members are accepted.

| Component | Members |
| --- | --- |
| coto | Existing names in WEB or SERVICES. The base revision covers the entire set. |
| firewall | guard.nft preserving COTO scopes, named sets and default-deny policy |
| linbpq, mercury, ardop, xara | One ARM64 executable named linbpq, mercury, ardopcf or xara respectively |
| nftables, wireguard-tools, direwolf | Matching arm64 old.deb and new.deb. Include the exact current version for rollback and a strictly newer tested package. |

Use trusted, redistributable inputs. Check licenses, dependencies and Debian maintainer scripts before signing. Package scripts run as root. No automatic dependency download is performed. Keep recovery compatible with the original settings schema. Test on a disposable Pi before releasing to operators.

The publisher signs the exact JSON payload and each ZIP using RSA-3072 with SHA-256 and PKCS#1 v1.5. It writes the base64 envelope catalog.json and SHA-256-named ZIPs locally. Publish the ZIPs first and replace catalog.json last on the RFNode GitHub release tagged coto-updates. Retain older assets through their expiration. Refresh the sequence before expiry. No assets are uploaded by the publisher.

## Recovery and verification

The root-only /var/lib/coto-software directory holds the last catalog, status, backup and any pending transaction. The backup includes private settings. Exclude it from distribution. The updater replaces only allowed software files, keeps configuration in place and retains one previous snapshot. Health failures restore software files and rollback packages. A pending transaction triggers recovery on worker exit or before networking at boot. A failed recovery keeps the backup and blocks further updates. A damaged filesystem or failure of Debian's own recovery can still require operator intervention.

Run python3 -B test_software.py with OpenSSL available and node test_software.cjs. The tests use a disposable key, fixture downloads and simulated service and package actions. Run test_continuity.py on isolated Linux to exercise the directory locks. Physical startup, Debian package scripts, real network delivery and power interruption on the target remain hardware acceptance checks.
