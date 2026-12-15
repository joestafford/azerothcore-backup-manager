# AzerothCore Backup Manager

Pull completed MySQL dumps from Linux over restricted SSH. The Mac checks the
source SHA-256 and gzip stream while piping into age, keeps an encrypted local
archive and stages a second copy in OneDrive Personal. A local checksum detects
accidental changes. It cannot authenticate a compromised server. A successful
fetch confirms staging only. Check OneDrive online and test recovery separately.

## Server prerequisites

Keep the existing database backup timer. Check `systemctl list-timers wow-backup.timer`
and the latest successful service log. Expect four root-owned directories under
`/var/backups/azerothcore` named daily, weekly, monthly and manual. Each file
`azerothcore-YYYY-MM-DD_HH-MM-SS.sql.gz` needs its adjacent .sha256 from
sha256sum using the basename. Timestamps use America/New_York. Weekly and monthly
hard links collapse into the daily namespace. Manual backups stay separate.
Only use trusted, root-controlled directories, including all ancestors.

## Set up the Mac

Run from this checkout with Python 3.9+ and SSH. Install age if needed.
Keep both private keys outside this checkout and outside cloud folders.

```sh
brew install age
umask 077
mkdir -p ~/.ssh ~/.config/wow-backup
ssh-keygen -t ed25519 -f ~/.ssh/wow-backup -C wow-backup
age-keygen -o ~/.config/wow-backup/recovery.key
age-keygen -y ~/.config/wow-backup/recovery.key > ~/.config/wow-backup/recipient.txt
python3 -B -m unittest -v
```

Save the age identity securely offline before scheduling. Only the public
recipient is needed for automation. Keep old identities for older archives.
Use a dedicated SSH key available to background jobs. If using a passphrase,
add it to the macOS keychain with `ssh-add --apple-use-keychain ~/.ssh/wow-backup`.
Transfer only export.py and ~/.ssh/wow-backup.pub to the server administrator.
Never send the private files or commit a real inventory.

## Install the Linux endpoint

On Ubuntu, from the directory containing export.py and wow-backup.pub, review
the files and run once as the administrator. Use a new dedicated account.
The forced command accepts one literal request, either list or get with a
catalogued name. It never passes user input to a shell for evaluation.

```sh
sudo adduser --disabled-password --gecos '' wowpull
sudo install -o root -g root -m 755 export.py /usr/local/sbin/wow-export
sudo install -d -o root -g root -m 755 /home/wowpull/.ssh
sudo chown root:root /home/wowpull
sudo chmod 755 /home/wowpull
printf '%s %s\n' 'restrict,command="sudo -n /usr/local/sbin/wow-export \"$SSH_ORIGINAL_COMMAND\""' "$(cat wow-backup.pub)" | sudo tee /home/wowpull/.ssh/authorized_keys >/dev/null
sudo chmod 644 /home/wowpull/.ssh/authorized_keys
sudo visudo -f /etc/sudoers.d/wowpull
```

Enter this single sudoers rule. The root-owned Python endpoint validates all
arguments. Do not grant access to the interpreter itself or a writable script.

```text
wowpull ALL=(root) NOPASSWD: /usr/local/sbin/wow-export
```

Check with `sudo visudo -c` and `sudo -u wowpull sudo -n /usr/local/sbin/wow-export list`.
Keep password login disabled and add no other keys. The account can read the
full backup contents. Revoke the key promptly if the laptop is lost.

## Connect and verify

Add a block to ~/.ssh/config before wildcard defaults, replacing the host.
Verify its SSH host fingerprint independently before trusting it.

```text
Host wow-backup
    HostName YOUR_SERVER
    User wowpull
    IdentityFile ~/.ssh/wow-backup
    IdentitiesOnly yes
    UseKeychain yes
    AddKeysToAgent yes
    ForwardAgent no
```

Sign into OneDrive Personal. Confirm ~/Library/CloudStorage/OneDrive-Personal is
the correct account and has space. Run from this checkout.

```sh
ssh -T wow-backup list
python3 backup.py fetch
python3 backup.py status
python3 backup.py verify
```

Archives live under ~/Backups/Restwow/Managed and the same relative path
inside OneDrive Personal. Both expose timestamps and categories. Only encrypted
data goes to OneDrive. The private local manifest records both source and
ciphertext hashes. Preserve it with the Mac archive. Verify may hydrate
online-only files. Check the provider dashboard for upload completion.
A missing daily backup within the last 36 hours raises an alert. If OneDrive
is unavailable, local copies are retried on the next run. If the laptop is
offline longer than server retention, expired source files cannot be recovered.
An interrupted run may leave an untracked file. Inspect and quarantine it
before retrying. Do not delete the manifest to clear errors.

## Schedule after testing

Before the first scheduled server dump, a manual archive can pass `verify`
while `fetch` reports a missing daily snapshot. The installer accepts verified
archives in this case. The freshness alert remains active until a recent daily
snapshot arrives, and the first healthy fetch writes `last-success`.

```sh
python3 install_agent.py
plutil -lint ~/Library/LaunchAgents/local.wow-backup.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/local.wow-backup.plist
launchctl print "gui/$(id -u)/local.wow-backup"
tail -30 ~/Library/Logs/wow-backup.log
```

Runs at login and 05, 11, 17 and 23 hours in the Mac's current time zone.
Missed calendar events during sleep can coalesce at wake. Check the log after
the first background run for SSH or macOS folder permission errors. Allow
notifications for osascript if prompted. The agent depends on this checkout
and Python path. To stop it, run
`launchctl bootout "gui/$(id -u)/local.wow-backup"` and move the plist out
of ~/Library/LaunchAgents. Revoke the server key and sudoers rule to remove
access. Existing archives remain intact.

## Retention

Run `python3 backup.py plan` to preview expired files. Only an explicit
`python3 backup.py prune` removes verified, tracked files. Review the plan,
check the clock and confirm cloud recovery before pruning. OneDrive propagates
these removals. Server deletions never directly trigger local deletions.

| Snapshot | Mac | OneDrive |
|---|---:|---:|
| Daily | 30 days | 90 days |
| Sundays | 12 weeks | 26 weeks |
| First of month | 12 calendar months | 36 calendar months |
| January 1 | 36 calendar months | Forever |
| Manual | Forever | Forever |

The longest matching window wins. No extra copies for overlapping dates.
Missed Sunday or first-of-month snapshots have no automatic substitute.

## Recovery drill

Download an archive through OneDrive independently. Compare its SHA-256 with
the cloud field in the local manifest when available. In a private directory
use the matching recovery identity and a new output filename.

```sh
umask 077
age -d -i ~/.config/wow-backup/recovery.key -o restore.sql.gz ARCHIVE.sql.gz.age &&
gzip -t restore.sql.gz && shasum -a 256 restore.sql.gz
```

Compare the digest with the source field. Test importing only on a disposable
isolated MySQL instance with no production connectivity. The dump names all
four databases and may replace existing tables. Disable event scheduling,
check the import exit status, inspect table counts and validate representative
data before considering recovery tested. Securely dispose of the test environment.

## Optional encrypted server configuration snapshots

On Ubuntu x86-64 the independent wow-config.timer runs at 04:05 Eastern
and catches up after downtime. It does not restart game services or lock
MySQL. The game user reads authserver.conf, worldserver.conf and modules/*.conf
under ~/azerothcore-wotlk/env/dist/etc plus the six named local systemd units
and their .d/*.conf overrides. See config_capture.py for the exact allowlist.
Other operating system files, keys, .dist templates, client assets and
databases are outside this snapshot. Settings can contain passwords.
The tar stream goes straight to age on the server using the public recipient.
Only ciphertext and its checksum are published to the existing backup folders.
The Mac preserves the ciphertext as-is. Keep the matching private key offline.

For the original database-only installation, stage install-config.sh,
config_capture.py, wow-config, wow-config.service, wow-config.timer and export.py
in a private server directory with the Mac's public recipient.txt and the
official age v1.4.0 linux-amd64 release tarball named age-linux.tar.gz.
Do not commit keys, binaries or archives. The installer checks the release
digest and the previous endpoint checksum. The current export.py is also accepted.
Run `sudo bash install-config.sh` as the game administrator. It creates the first
daily snapshot, updates the restricted endpoint and starts the timer.
The age tool is private to this service. Update its pinned release and digest
when upgrading. A recipient change must also be installed on the server.

Check `systemctl list-timers wow-config.timer` and `sudo journalctl -u wow-config.service`.
Use `sudo /usr/local/sbin/wow-config` for an additional permanent manual copy.
Server daily, Sunday and first-of-month copies expire after 14, 56 and 365 days
respectively. Manual copies never expire automatically. The database command
remains independent. Run the usual Mac fetch and verify commands. Once the Mac
tracks any config archive, a missing recent daily config raises a separate alert.

To check contents without extracting credentials to disk, use a trusted archive
and list only names on the recovery machine.

```sh
set -o pipefail
age -d -i ~/.config/wow-backup/recovery.key ARCHIVE.config.tar.gz.age | tar -tzf -
```

Restore into a private empty directory as an unprivileged user. Review paths,
permissions and unit settings before copying any files onto a replacement host.
Never unpack directly into a running server. To stop future snapshots, disable
wow-config.timer with systemctl disable --now. Existing files remain available.

### Installation manifest (schema 1)

New encrypted configuration snapshots include installation.json. The collector
runs as the game user. No separate timer, SSH permission or database change
is required. For the original configuration collector, stage config_capture.py
and update-manifest.sh together and run `sudo bash update-manifest.sh`. This
checks the original collector hash, retains the previous version and makes
one manual configuration snapshot. For fresh installs use install-config.sh.

The manifest records the UTC collection time, core and module directory names,
Git HEADs, dirty flags and sanitized GitHub origins. Other origins are omitted.
It includes selected build/CMakeCache.txt settings, CMake cache version and
configured compiler IDs and versions from generated CMake metadata. Cached
module settings can outlive the checkout. Neither directories nor settings
prove which modules were linked. Installed and readable running server
executables are identified by SHA-256 and embedded revision when available.
No binaries, local diffs, branch credentials or raw cache files are included.

Review warnings before recovery. A checkout can be newer than a running
binary, and embedded build metadata can be stale. A dirty tree requires
separate preservation of local changes. A missing checkout, build cache or
process may yield incomplete metadata without blocking configuration backups.
Older snapshots remain readable without the manifest. To inspect only the
manifest from a trusted snapshot, stream it locally with:

```sh
set -o pipefail
age -d -i ~/.config/wow-backup/recovery.key ARCHIVE.config.tar.gz.age | tar -xzOf - installation.json
```

For recovery, inspect mismatches first, clone trusted repositories at the
recorded commits, restore any separately preserved edits and reproduce the
recorded build choices on an isolated host. Compare results and test before
deployment. Hashes identify exact files but do not guarantee reproducible builds.
