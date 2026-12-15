# Installing Repair Tracker on the Ubuntu host

This is for an Ubuntu 24.04 host on your home network, such as the Intel NUC. It installs the
app so that it starts at boot, locks it in a small sandbox, sets up a firewall, and backs it up
to an encrypted USB stick.

**Status.** The Python parts (backup, restore, the app) and the scripts' logic are covered by
automated tests. The scripts have not yet been run on a real host, a real USB stick or real
systemd, because those cannot be tested from a development machine. Do the dry run first, and
read the checks at the end of each part.

## 1. Before you start

- A host with Ubuntu 24.04 and a working network connection.
- You can SSH in with a key (not just a password), and you know the address of the computer you
  will SSH from. The installer needs it for the firewall rule.
- A USB stick you do not mind erasing, for backups. A second one is better.
- The project folder copied to the host, for example with `git clone`.

## 2. See what the installer would do

```
cd repair-tracker
sudo ./deploy/install.sh --dry-run --yes \
  --base-url http://nuc.local:8080 \
  --lan 192.168.1.0/24 \
  --ssh-from 192.168.1.10
```

Use your own values:

| Option | Meaning |
|---|---|
| `--base-url` | The address your phones will use. It goes into the QR codes on labels. |
| `--lan` | The home network, which is allowed to reach the app. Check it with `ip route`. |
| `--ssh-from` | The one address (or small network) allowed to SSH in. |

A dry run prints every command with a `+` in front and changes nothing. Read it through.

## 3. Install

```
sudo ./deploy/install.sh \
  --base-url http://nuc.local:8080 --lan 192.168.1.0/24 --ssh-from 192.168.1.10
```

It asks before the larger steps. In order, it:

1. Installs Python, Flask, Pillow, segno, gunicorn, cryptsetup, ufw and unattended-upgrades (and the small helper gunicorn needs) from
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

Then make your first user, and open the address on your Mac or phone:

```
sudo repair-tracker-admin create-user yourname
```

`repair-tracker-admin` runs the app's own commands as the app's user:
`create-user`, `check-stock`, `check-history` and `reindex-search`.

## 4. What the installer sets up

| Where | What |
|---|---|
| `/opt/repair-tracker/app` | The app's code. Owned by root, read-only to the app. |
| `/var/lib/repair-tracker` | The database, photos, documents and session secret. The only place the app can write. |
| `/etc/repair-tracker/repair-tracker.env` | Settings: the address the app listens on, and the base URL for QR codes. |
| `/etc/repair-tracker/backup.conf` | Backup settings, and where the stick and its key file are. |
| `repair-tracker.service` | The web app, run by gunicorn as `repairtracker`, restarted if it fails. |
| `repair-tracker-backup.timer` | Runs a backup 5 minutes after every start, and daily if the host stays on. |

The service runs with `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`,
`PrivateDevices`, no capabilities, and network access limited to ordinary network and local
sockets. It can write only to its own data folder.

The app listens on plain HTTP. Anyone on the allowed network can read the traffic, including the
sign-in. That is acceptable on a home network behind a firewall and a separate guest network, and
HTTPS comes in a later phase.

## 5. Prepare the backup stick

This is done by hand so that you see each step. **These commands erase the stick.** Find the
right device first. Getting the letter wrong would erase another disk.

```
lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINTS
```

The stick shows `usb` under TRAN and has the size you expect. Below it is called `/dev/sdX`.
Use the whole device, not a partition. If it has no partitions, a name like `sdb` is right.

**5a. Make the key file.** It unlocks the stick without a person typing. It lives only on the host.

```
sudo dd if=/dev/urandom of=/etc/repair-tracker/backup.key bs=64 count=1
sudo chmod 600 /etc/repair-tracker/backup.key
```

**5b. Encrypt the stick with a recovery passphrase.** It asks you to type `YES` in capitals, then
for a passphrase twice. **Write this passphrase down and keep it away from the host**, in a
password manager or on paper. It is the only way in if the host dies and the key file is lost.

```
sudo cryptsetup luksFormat --type luks2 --label rt-backup /dev/sdX
```

**5c. Add the key file as a second way in.** It asks for the passphrase you just chose.

```
sudo cryptsetup luksAddKey /dev/sdX /etc/repair-tracker/backup.key
```

**5d. Put a filesystem on it.**

```
sudo cryptsetup open --key-file /etc/repair-tracker/backup.key /dev/sdX rt-setup
sudo mkfs.ext4 -L rtbackup /dev/mapper/rt-setup
sudo cryptsetup close rt-setup
```

**5e. Check the host can find it by its label.**

```
ls -l /dev/disk/by-label/ | grep rt-backup
```

If nothing shows, find its unique id with `sudo blkid /dev/sdX`, and in
`/etc/repair-tracker/backup.conf` set
`BACKUP_DEVICE=/dev/disk/by-uuid/THE-UUID`.

**5f. Make the first backup, by hand.**

```
sudo repair-tracker-backup --force
journalctl -u repair-tracker-backup -n 20
```

The warning "No backup has been made yet" at the top of the app disappears once a backup works.
Unplug the stick afterwards. It is only unlocked and mounted while a backup runs.

**A second stick.** Repeat 5b to 5e for it, skipping 5a, using the same key file. Swap it in once
a month and keep the other unplugged somewhere else. A stick that is plugged in can be damaged
by anything that damages the host, and a stick in a drawer cannot.

## 6. Test a restore, before you need one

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

## 7. Recovering after a disaster

On a new or rebuilt host:

1. Install as in part 3.
2. Unlock the stick by hand with the recovery passphrase, if the key file is gone:

   ```
   sudo cryptsetup open /dev/disk/by-label/rt-backup rt-restore
   sudo mkdir -p /mnt/rt && sudo mount /dev/mapper/rt-restore /mnt/rt
   ```

3. Restore from it:

   ```
   sudo repair-tracker-restore --source-dir /mnt/rt
   ```

   It stops the app, moves any existing database to `before-restore-...` instead of deleting it,
   restores, and starts the app again. If the backup is damaged it refuses before changing
   anything. `--generation NAME` picks an older backup (see `--list`).

4. Lock the stick again:

   ```
   sudo umount /mnt/rt && sudo cryptsetup close rt-restore
   ```

After a restore the app shows a warning until you make a new backup:
`sudo repair-tracker-backup --force`.

## 8. How backups behave

- A backup runs 5 minutes after every start and daily while the host stays on. If one was made
  less than 6 hours ago, it is skipped, so rebooting several times does not use up your history.
- The newest 10 backups are kept. Photos and PDFs are stored once and shared between them.
- The database is copied with SQLite's own backup, which is safe while the app is running. The
  copy is checked before it is kept.
- A backup is built in a temporary folder and renamed when complete. Pulling the stick part way
  through leaves no half-finished backup that looks real.
- A damaged live photo or PDF is skipped and reported, and the rest of the backup still happens.
- If the stick is missing, will not unlock, or anything fails, the app shows a warning on every
  page. It also warns if no backup has succeeded for 30 days.
- The stick is mounted `noexec,nosuid,nodev`, and is unmounted and locked again even after an
  error.

## 9. Everyday commands

```
sudo systemctl restart repair-tracker     # after changing the env file
journalctl -u repair-tracker -f           # watch the log
sudo repair-tracker-backup --force        # back up now
sudo repair-tracker-admin check-stock     # check the stock figures add up
sudo repair-tracker-admin check-history   # check each item's status history agrees
sudo repair-tracker-admin reindex-search  # rebuild search if it seems wrong
sudo apt update && sudo apt upgrade       # Ubuntu security updates also happen by themselves
```

To upgrade the app: update the project folder on the host (`git pull`), then run
`sudo ./deploy/install.sh --yes` again. The installer copies the database first, and database changes run when the app starts.

The upgrade that added the status history behind the stage bar (migration 0008) rebuilds each item's status history from the activity log. Afterwards run `sudo repair-tracker-admin check-history`. It should say the histories are consistent. If it names an item, open that item and compare the repair log with the bar. It means the log was missing a line, and the item's history was made to end in the right place.

## 10. Known limits

- Not tested on real hardware yet. Report anything that behaves differently from this guide.
- No HTTPS yet. The sign-in and everything else travel unencrypted across the home network.
- Photos and documents cannot be deleted, so backups only ever add to the shared file store.
- There is no uninstall script. To remove it: stop and disable the service and timer, delete the
  unit files and `/opt/repair-tracker`, and keep or delete `/var/lib/repair-tracker` as you wish.
- The firewall rules are for IPv4 sources. Incoming IPv6 is blocked by default.
