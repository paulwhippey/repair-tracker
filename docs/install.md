# Installing Repair Tracker on the Ubuntu host

This is for an Ubuntu 24.04 host on your home network, such as the Intel NUC. It installs the
app so that it starts at boot, locks it in a small sandbox, sets up a firewall, and backs it up
to a folder on the host's own disk.

**Status.** The Python parts (backup, restore, the app) and the scripts' logic are covered by
automated tests that use fake `systemctl`, `runuser` and similar commands, because real systemd
and root cannot be tested from a development machine. An earlier version has been installed on
the NUC. The newest changes (backups to the local disk, and the installer no longer taking
`--base-url`) have not been confirmed on the host. Do the dry run first, and read the checks at
the end of each part.

## 1. Before you start

- A host with Ubuntu 24.04 and a working network connection.
- You can SSH in with a key (not just a password), and you know the address of the computer you
  will SSH from. The installer needs it for the firewall rule.
- The project folder copied to the host, for example with `git clone`.

## 2. See what the installer would do

```
cd repair-tracker
sudo ./deploy/install.sh --dry-run --yes \
  --lan 192.168.1.0/24 \
  --ssh-from 192.168.1.10
```

Use your own values:

| Option | Meaning |
|---|---|
| `--lan` | The home network, which is allowed to reach the app. Check it with `ip route`. |
| `--ssh-from` | The one address (or small network) allowed to SSH in. |

A dry run prints every command with a `+` in front and changes nothing. Read it through.

## 3. Install

```
sudo ./deploy/install.sh \
  --lan 192.168.1.0/24 --ssh-from 192.168.1.10
```

It asks before the larger steps. In order, it:

1. Installs Python, Flask, Pillow, gunicorn, bluez (to pair the label printer), ufw and unattended-upgrades (and the small helper gunicorn needs) from
   Ubuntu's own packages. These get security fixes through the normal updates, so there is nothing
   from PyPI or npm to watch.
2. Creates a system user, `repairtracker`, with no password, no shell and no home folder.
3. Copies the app to `/opt/repair-tracker/app`, owned by root. The app cannot change its own code.
4. Writes `/etc/repair-tracker/repair-tracker.env` (settings) and `backup.conf`. Existing files
   are never overwritten.
5. Installs the systemd service, starts it, and checks that it answers.
6. With your agreement, enables the backup timer.
7. Turns on the firewall, but only if you gave `--lan` and `--ssh-from`. The SSH rule goes in
   first. If anyone is connected over SSH from an address outside `--ssh-from`, it stops without
   touching the firewall, because the firewall would cut them off.
8. If your login has an SSH key, offers to turn off SSH password logins and root login. It checks
   its own change with `sshd -t` and removes it if that fails.
9. Makes sure automatic security updates are on.

Running it again is safe. An upgrade takes a copy of the database first (kept in
`/var/lib/repair-tracker/pre-upgrade`, the last three), keeps your settings and data, and
restarts the app. Database changes run when the app starts.

**Check it worked**

```
systemctl status repair-tracker          # active (running)
journalctl -u repair-tracker -n 30       # the app's log
sudo ufw status verbose                  # only SSH and the app port, from your addresses
curl -I http://127.0.0.1:8080/login      # 200 OK
```

Then make your first user, and open the address on your Mac:

```
sudo repair-tracker-admin create-user yourname
```

`repair-tracker-admin` runs the app's own commands as the app's user:
`create-user`, `check-stock`, `check-history`, `reindex-search`, `delete-item` and `host-status`.

## 4. What the installer sets up

| Where | What |
|---|---|
| `/opt/repair-tracker/app` | The app's code. Owned by root, read-only to the app. |
| `/var/lib/repair-tracker` | The database, photos, documents and session secret. The only place the app can write. |
| `/etc/repair-tracker/repair-tracker.env` | Settings: the address the app listens on, and whether HTTPS is on. |
| `/etc/caddy/Caddyfile` | Only with `--https`. Caddy's settings, written by the installer. |
| `/etc/repair-tracker/backup.conf` | Backup settings: the folder the backups go in, and how many to keep. |
| `repair-tracker.service` | The web app, run by gunicorn as `repairtracker`, restarted if it fails. |
| `repair-tracker-backup.timer` | Runs a backup 5 minutes after every start, and daily if the host stays on. |
| `repair-tracker-smart.timer` | Checks the disks' health 10 minutes after every start, and daily. It runs as root and writes `/var/lib/repair-tracker/smart-status.json`, which the Host page reads. |
| `repair-tracker-uninstall` | Removes it all again (see part 11). |

The service runs with `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`,
`PrivateDevices`, no capabilities, and network access limited to ordinary network and local
sockets. It can write only to its own data folder.

Unless you turn on HTTPS (part 5), the app listens on plain HTTP. Anyone on the allowed network
can read the traffic, including the sign-in.

## 5. HTTPS
Plain HTTP lets anyone on the network read what is sent, including the password. HTTPS stops
that. The installer sets it up with Caddy, a web server that sits in front of the app and
makes its own certificate authority, because no public authority will sign for a name such as
`ronalson.local`. Each computer then has to be told once to trust that authority.

**Install it.** Add `--https` and the host's name to the installer:
```
sudo ./deploy/install.sh --yes --https ronalson.local \
  --lan 192.168.1.0/24 --ssh-from 192.168.1.10
```
It installs Ubuntu's `caddy` package, writes `/etc/caddy/Caddyfile` (a Caddyfile that was there
is kept as `Caddyfile.pre-repair-tracker`), checks it with `caddy validate` and starts Caddy. It
moves the app to `127.0.0.1:8080` so that nothing but Caddy can reach it, turns on
`REPAIR_TRACKER_HTTPS=1`, opens ports 443 and 80 (80 only to send people to 443) to `--lan`, and
closes the app's own port. It copies Caddy's certificate to `/var/lib/repair-tracker/https/root.crt`
and checks that `https://ronalson.local` answers. Run `--dry-run` first to read the plan.

**Make each computer trust it.** Do this once on every laptop and on the workshop iMac.
1. Open `https://ronalson.local`. The browser warns that the connection is not private. Go on
   past the warning, sign in, open **Config**, and press **Download the certificate**. (Or copy
   `/var/lib/repair-tracker/https/root.crt` from the host with `scp`.)
2. **Firefox.** Settings, Privacy & Security, scroll to Certificates, View Certificates,
   Authorities, Import. Choose the file, tick **Trust this CA to identify websites**, and press
   OK. Firefox keeps its own list of authorities and does not use the Mac's keychain unless you
   switch that on, so do this in Firefox on each computer, and again for any other Firefox profile.
3. **Safari or Chrome on a Mac.** Open the file in Keychain Access and add it to the **System**
   keychain. Double-click it, open **Trust**, and set **When using this certificate** to
   **Always Trust**.
4. Close the browser tab and open `https://ronalson.local` again. There should be no warning, and
   the Config page should say it was loaded over HTTPS.

The file is Caddy's *root* certificate, which lasts ten years. The certificate for `ronalson.local`
itself lasts only hours, and Caddy renews it by itself, including after the host has been off.
Nothing needs doing again on the computers.

**Things to know**
- **Keep it to your own computers.** Anyone who gets the authority's key from the host could
  pass for any website to a computer that trusts it. The key is readable only by Caddy, in
  `/var/lib/caddy/.local/share/caddy/pki/authorities/local/`. Do not copy it anywhere.
- **The warning is not a lock-out.** The app sends a header that makes a browser insist on HTTPS
  for a week (`REPAIR_TRACKER_HSTS_SECONDS`, set to 0 to switch it off). Browsers ignore the
  header when they were given a warning, so clicking past it before the certificate is trusted
  is safe. If you ever need plain HTTP back, see "Going back" below.
- **The name must match.** The certificate is for `ronalson.local` only. Opening the app by its
  IP address will warn. The Mac finds `.local` names with Bonjour, so nothing is needed in DNS.
- **Backups and the certificate.** The certificate authority lives in `/var/lib/caddy`, which
  is not in the app's backups. If the host is rebuilt, the authority is made again and each
  computer has to trust the new one.
- **If Caddy will not start**, the app is unreachable from other computers, because it listens
  on the host only. `journalctl -u caddy -n 50` says why. SSH still works.

**Going back to plain HTTP.** On the host, in `/etc/repair-tracker/repair-tracker.env`, set
`REPAIR_TRACKER_BIND=0.0.0.0:8080` and `REPAIR_TRACKER_HTTPS=0`. Then
`sudo systemctl disable --now caddy`, `sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp`,
and `sudo systemctl restart repair-tracker`. A browser that saw the HSTS header keeps insisting
on HTTPS for up to a week for that name.

**Trying it on a Mac.** Plain `http://localhost:5000` is fine for development. To see HTTPS
there, `brew install caddy` and run `caddy reverse-proxy --from localhost --to 127.0.0.1:5000`.
Caddy makes a local certificate and asks to trust it. Leave `REPAIR_TRACKER_HTTPS` unset
unless you use that, because a secure-only cookie will not stay signed in over plain
`http://localhost` in Safari.
## 6. Make the first backup
Backups go to `/var/backups/repair-tracker` on the host's own disk. There is nothing to prepare.
The folder is made the first time, and only the app's user and root can read it. The backups are
not encrypted, so anyone who can read the disk can read them, as they can read the live data.
```
sudo repair-tracker-backup --force
journalctl -u repair-tracker-backup -n 20
```
The warning "No backup has been made yet" at the top of the app disappears once a backup works.
**A backup on the same disk does not survive that disk failing, or the host being stolen or
burnt.** Copy `/var/backups/repair-tracker` somewhere else now and then, for example to a USB
disk, a laptop or a cloud drive. To keep the backups on another disk, mount it and set
`BACKUP_DIR` in `/etc/repair-tracker/backup.conf` to its folder. Backups then go into a folder
called `repair-tracker` inside it.

### A second copy, on a USB disk
Plug in a disk, mount it (for example at `/mnt/usb-backup`), and add this to `/etc/repair-tracker/backup.conf`:
```
BACKUP_COPY_DIR=/mnt/usb-backup
```
Every backup then runs twice, into `/mnt/usb-backup/repair-tracker`, with its own newest 10. The folder must exist and be a mount point, so a disk that is not plugged in is never written to the host's own disk by mistake. Set `BACKUP_COPY_ANY_FOLDER=1` to allow an ordinary folder, such as one a cloud drive syncs. If the second copy fails, the app shows the same failed backup warning. To restore from it, use `sudo repair-tracker-restore --source-dir /mnt/usb-backup`. This has not been tried on the host yet.
## 7. Test a restore, before you need one

A backup you have never restored is a guess. This restores the newest backup into a scratch
folder and leaves the running app alone:

```
sudo repair-tracker-restore --list
sudo repair-tracker-restore --data-dir /tmp/restore-test --yes
sudo ls -la /tmp/restore-test /tmp/restore-test/uploads
sudo rm -rf /tmp/restore-test
```

Every file is checked against its checksum before anything is restored, and the restore stops if
any is wrong.

## 8. Recovering after a disaster

On a new or rebuilt host:

1. Install as in part 3.
2. Put the backups back on the host. If they were copied elsewhere, copy the `repair-tracker`
   folder into `/var/backups`, or keep it where it is and use `--source-dir` in the next step.
3. Restore from it:
   ```
   sudo repair-tracker-restore
   ```
   Add `--source-dir FOLDER` if the backups are somewhere else (the folder that contains
   `repair-tracker`). It stops the app, moves any existing database to `before-restore-...`
   instead of deleting it, restores, and starts the app again. If the backup is damaged it
   refuses before changing anything. `--generation NAME` picks an older backup (see `--list`).
After a restore the app shows a warning until you make a new backup:
`sudo repair-tracker-backup --force`.

## 9. How backups behave

- A backup runs 5 minutes after every start and daily while the host stays on. If one was made
  less than 6 hours ago, it is skipped, so rebooting several times does not use up your history.
- The newest 10 backups are kept. Photos and PDFs are stored once and shared between them.
- The database is copied with SQLite's own backup, which is safe while the app is running. The
  copy is checked before it is kept.
- A backup is built in a temporary folder and renamed when complete. A power cut part way
  through leaves no half-finished backup that looks real.
- A damaged live photo or PDF is skipped and reported, and the rest of the backup still happens.
- If a backup fails, the app shows a warning on every
  page. It also warns if no backup has succeeded for 30 days.

## 10. Everyday commands

```
sudo systemctl restart repair-tracker     # after changing the env file
journalctl -u repair-tracker -f           # watch the log
sudo repair-tracker-backup --force        # back up now
sudo repair-tracker-admin check-stock     # check the stock figures add up
sudo repair-tracker-admin check-history   # check each item's status history agrees
sudo repair-tracker-admin reindex-search  # rebuild search if it seems wrong
sudo repair-tracker-admin host-status     # disk, memory, temperature, updates, backups
sudo repair-tracker-admin delete-item R-0007 --user alice   # delete an item made by mistake
sudo systemctl start repair-tracker-smart  # check the disks' health now
sudo apt update && sudo apt upgrade       # Ubuntu security updates also happen by themselves
```

To upgrade the app: update the project folder on the host (`git pull`), then run
`sudo ./deploy/install.sh --yes` again. The installer copies the database first, and database changes run when the app starts.

When upgrading a host that was installed before the status history existed (migration 0008), the upgrade rebuilds each item's history from the activity log. Afterwards run `sudo repair-tracker-admin check-history`. It should say the histories are consistent. If it names an item, open that item and compare the repair log with the stage bar. It means the log was missing a line, and the item's history was made to end in the right place.
An old `REPAIR_TRACKER_BASE_URL` line in `/etc/repair-tracker/repair-tracker.env` is no longer used, and can be deleted. Labels no longer hold a web address.

### Pairing the label printer
The app prints labels on the Nelko P21 over Bluetooth, from the host. Do this once. The printer
must be switched on, with a roll loaded and the lid shut, and close to the host. Disconnect it
from the Nelko app on any phone first, because it accepts only one connection at a time.
```
sudo systemctl status bluetooth      # should be active (running)
sudo rfkill unblock bluetooth        # only if it says Bluetooth is blocked
sudo bluetoothctl
  power on
  agent on
  scan on                            # wait for a device called P21, and note its address
  pair AA:BB:CC:DD:EE:FF
  trust AA:BB:CC:DD:EE:FF
  scan off
  exit
```
The P21 asks for no PIN. Then, in the app, open **Config**, find **Label printer**, type the
address, and press **Save the printer**. Press **Check the printer**. It says whether the printer
is ready and how much battery it has, and prints nothing. Once a printer is saved, a **Print
label** button appears under the label on every item and stock page.

Print one label and look at it. The barcode's bars are only 2 dots wide, so if they have run
together, lower **Print darkness** on the Config page (the default is 10 out of 15, which prints the same as the Nelko app), and if the
print is faint, raise it. Then scan the label.

If printing fails, the message says why. A printer that is off, out of range, or already
connected to a phone cannot be reached. After a reboot of the host nothing needs doing again.
The app can use Bluetooth because the service is allowed `AF_BLUETOOTH` (and nothing beyond
network and local sockets). That setting is in `repair-tracker.service`, which the installer
updates, so run the installer after upgrading.
### Host status
The same figures are on the Host page in the app (a link on the Reports page, and in the banner when something needs attention).
```
sudo repair-tracker-admin host-status           # print everything
sudo repair-tracker-admin host-status --check   # exit with an error if anything needs attention
```
A banner appears at the top of every page when a disk is 85% full or more, memory is nearly all used, the host is hot, or a restart is needed to finish an update. To turn the banner off, add `REPAIR_TRACKER_HOST_BANNER=0` to `/etc/repair-tracker/repair-tracker.env` and restart the app. Backups are on the same disk as the data unless you changed `BACKUP_DIR`, and the page says so. The backup folder is only known after the first backup has run.
### Disk health

The Host page has a Disk health section. It shows what each disk says about itself, from the last check. It says "Not checked yet" until the check has run, which is 10 minutes after the host starts, or straight away with the command above. `smartmontools` is installed for it. A virtual machine, or a disk behind some USB and RAID adapters, may give no figures, and the page says so. A warning here means copy the data off and plan to replace the disk. Serial numbers are not shown.
### Deleting a photo, a document or a component

These are done in the app, with a Delete button and then a page that says what will go and asks for confirmation. Make a backup first if unsure, because there is no undo.
- A photo: the file is kept if another photo uses the same picture. Only the activity log notes it.
- A document: its links and file go. Notes in repair logs keep their words without the link.
- A component: only if it was never used on a repair. A used one cannot be deleted.
### Deleting an item

For an item made by mistake. Make a backup first, because it cannot be undone.
```
sudo repair-tracker-backup --force
sudo repair-tracker-admin delete-item R-0007 --user alice --dry-run   # show what would go
sudo repair-tracker-admin delete-item R-0007 --user alice
```
The code can be the `R-` code or the 12 digit Item ID. `--user` is who is doing it, and goes on the
activity log. The command lists what will be deleted (repair log, status history, photo records,
document links and parts used) and asks you to type the Item ID. `--yes` skips the question.
- The parts used go back into stock, with a "returned" stock movement, so the stock figures still
  add up. Use `--keep-stock` if they really were used up.
- A photo file is deleted from disk only if no other photo uses it.
- The activity log keeps a line saying who deleted what.
- If it was the newest item, the next item added reuses its `R-` code.
- Afterwards run `check-stock` and `check-history`. Old backups still hold the item.
## 11. Known limits

- The newest version is not confirmed on the host yet. Report anything that behaves differently from this guide.
- Without `--https`, the sign-in and everything else travel unencrypted across the home network.
- The web app can delete a photo, a document or a component that was never used, and cannot delete an item. `delete-item` removes an item made by mistake. Backups keep every photo and PDF they have seen, so they only ever add to the shared file store.
- The second backup copy, the disk health check and the uninstall script have not been tried on the host yet.
- Running the installer again does not remove an old timer or setting that a newer version no longer uses. The uninstall script removes the ones it knows.

## 12. Uninstalling
See what would happen first:
```
sudo repair-tracker-uninstall --dry-run
sudo repair-tracker-uninstall
```
It removes the services and timers, `/opt/repair-tracker`, the `repair-tracker-*` commands and `/etc/repair-tracker`. If `--https` was used and a Caddyfile existed before, that one is put back. Otherwise Caddy's file is removed and Caddy is stopped. **The data and the backups are kept.** The packages the installer added stay installed.

| Option | What it does |
|---|---|
| `--delete-data` | Also deletes `/var/lib/repair-tracker` and the `repairtracker` user. Cannot be undone. |
| `--delete-backups` | Also deletes the backups, and the second copy if one is set. Cannot be undone. |
| `--lan CIDR` | Also removes the firewall rules the installer added for that network (ports 80, 443 and the app's, `--port` if it was changed). The SSH rule and the firewall stay on. |
| `--restore-ssh` | Also removes the SSH settings that turned off passwords and root login. This makes the host less safe. |
| `--yes` | Does not ask. With the delete options this counts as the confirmation. |

Deleting data or backups asks you to type a phrase, unless `--yes` is given. With no terminal and no `--yes` the script stops.
- The firewall rules are for IPv4 sources. Incoming IPv6 is blocked by default.
