# COTO packet radio node

COTO is a Raspberry Pi OS Lite ARM64 station built around LinBPQ and Dire Wolf. It includes a browser dashboard, radio profiles, modem monitors, Wi-Fi provisioning and recovery, nftables, and optional 44Net access. The version in BUILD is the image release number.

## Source and local build inputs

The private directory contains dashboard and node runtime source and installation defaults. The coto directory contains the base installer and configuration samples. Local station credentials, recovery snapshots, downloaded packages and images stay outside Git. The repository uses an allowlist in .gitignore. Add a rule for new source directories or top-level files when needed.

The image tools currently expect this checkout to be named work, alongside an outputs directory. Run them from the parent directory. The image build requires Python with PyYAML, pyfatfs, Pillow and qrcode, and uses a Windows Consolas font. Supply the matching Build 29 inputs from a trusted local build workspace:

- work/raw.img and work/boot.fat
- work/bpq
- work/private/ardopcf, mercury, scope_math.so, xara-arm64.tgz and html.zip
- outputs/COTO-login.pub containing the deployment SSH public key

With those inputs in place, run python work/make.py. The script validates its base image and writes the new image and checksum to outputs. Run python work/reconcile.py for offline image validation. Live reconciliation is specific to the existing COTO installation.

The upstream Xara checkout is maintained separately. To recover the local source modifications, check out commit d4c1ef74196a3e563f07faf44bceb762f8032ea2 from https://github.com/NR5P/xara and apply patches/xara-d4c1ef7.patch from that checkout using git apply. The packaged ARM64 modem binaries are local build inputs.
