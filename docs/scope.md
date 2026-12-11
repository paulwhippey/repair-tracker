# Repair Tracker: Scope

Status: draft for future work. Nothing has been built.

## Purpose

A small web app on a Linux host to track electronic items bought, repaired and sold on, keep a searchable repair log, control component stock and show profit per item. It is also a learning project, so the design favours clarity over cleverness.

## Users

Two people, each with their own login. Every change records who made it and when. Both have the same permissions. Use is from the home network only.

## In scope

1. Repair tracking. Items move through: acquired, diagnosing, waiting for parts, repaired, listed, sold, scrapped. The status is changed from a drop-down on the item page, which offers only the moves the flow allows. There is no owner field, because the items belong to the user. Each item has an Item ID in the form YYYYMMDDSSSS (the date acquired, then a number that counts up through that day's items), which is the number marked on the item to check that a buyer has returned the same one. The app suggests the next free number, an existing number from a spreadsheet can be typed in, and no two items can share one. The R-0001 code stays as the app's own short code. Each item records its serial number and a free text description of the repair seal fitted to it, so a buyer tampering with a sold item can be spotted.
2. Profit tracking. Per item: purchase price, parts cost (from stock used), fees and sale price, giving profit. Totals across all sold items. Scrapped items are not in the totals. Parts cannot be changed once an item is sold or scrapped.
3. Repair log. Notes and photos per item, searchable by make, model, fault or component.
4. Stock control. Components with part number, description, package, location, quantity, minimum level and average cost. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
5. PDF library. Schematics and datasheets uploaded once (up to 50 MB each), given a title and tags, and opened in the browser's built-in viewer. Repairs and components link to a document, with an optional page number. Linking a document to a repair adds an entry to its repair log.
6. Labels. QR labels for items and stock bins, sized 14 x 40 mm for the Nelko P21. Each shows a QR code, the Item ID or part number in large type, the code, and the make and model or the location. The app produces the image as it reads (320 x 96 pixels) and turned a quarter turn either way (96 x 320 pixels), to download and print from the Nelko app. A later step adds a Print label button that sends the label to the P21 over Bluetooth from the host.
7. Scanning. The phone's normal camera app reads the QR codes, which open the item or component. The address in the code comes from a base URL setting. In-app camera scanning on iPhone and Android follows once HTTPS is in place.
8. Start on boot. The app starts automatically after boot and restarts if it fails, from a systemd service in a sandbox. An install script sets this up on Ubuntu 24.04 and can be run again to upgrade.
9. Backups. An automatic backup shortly after each boot (and daily while the host stays on) to an encrypted USB stick, with the newest 10 kept, checksums on everything, a restore script that checks the backup before changing anything, a way to test a restore without touching live data, and a warning at the top of every page when the stick is missing or a backup fails.
10. Security hardening appropriate to a home network: a firewall, key-only SSH where a key exists, the app confined to its own user and folder, and automatic security updates.
11. Search from a box on every page, across Item IDs, makes, models, serial numbers, faults, seal details, repair logs, part numbers, component details and document titles and tags. Words can be part of a word. Results are grouped and highlighted.
12. CSV export of items, components and stock movements, for spreadsheets.

## Out of scope for the first version

- Public internet access.
- Owner or customer records, invoicing, or marketplace integration.
- Making scanned PDFs searchable by their text. Search is by title and tag.
- Printing to any printer other than the Nelko P21.
- A mobile app. The web app is used from a phone browser.
- More than two users, or different permission levels.
- Deleting photos, documents or components. A mistaken upload stays for now.
- Unit costs finer than a penny.

## Constraints and decisions

| Decision | Choice | Reason |
|---|---|---|
| Interface | Web app in a browser | Works on the host, phones and laptop with nothing to install |
| Language and framework | Python and Flask | Familiar language, small, easy to read |
| Database | SQLite | Single file, no server, easy to back up |
| Front end | Server-rendered HTML, no npm | Removes the JavaScript supply chain risk |
| Dependencies | Ubuntu apt packages where possible, pinned and hashed PyPI otherwise | Security updates arrive automatically |
| Operating system | Ubuntu 24.04.5 LTS (Python 3.12.3) | Long security support. Matches the Ubuntu 24.04 runner used by CI |
| Backup target | LUKS-encrypted ext4 USB stick | Encrypted and kept offline except during backup |
| HTTPS | Later phase, Caddy with a local certificate authority | Needed for in-app camera scanning |
| Network | Guest wifi separate from the main network, managed on the router | Keeps visitors away from the host |
| Label printing | Direct over Bluetooth Classic using our own small module, with image download as the fallback | Avoids depending on a third-party script |

## Assumptions to confirm

- The Nelko P21 prints at 203 dpi with a 96-dot (12 mm) wide head, so a 14 x 40 mm label is a 96 x 320 pixel image. This comes from a community reverse-engineering project (merlinschumacher/nelko-p21-print), not from Nelko. Verify by printing one test label.
- The host is an Intel NUC5i3RYK (i3 CPU, 8 GB RAM, 111.8 GB SSD) running Ubuntu 24.04.5 LTS with Python 3.12.3. Updates have been applied, and `bluetoothctl` reports a Bluetooth controller. The CMOS battery has been replaced, so the clock should survive power-off.
- The host is powered on only when needed, so backups run at boot, not on a schedule.
- Where the recovery passphrase for the encrypted stick will be stored.

## Success criteria

- A repair can be created, annotated, linked to a datasheet, completed and sold, with the profit shown correctly.
- Using a part reduces stock by the right amount, and never takes it below zero.
- The app and backup both work after a cold boot with no manual steps beyond plugging in the stick.
- A restore from the USB stick onto a fresh host is tested once and works.
- The app is not reachable from the guest network.

## Effort

A small build, roughly one to two working sessions for the first version including tests, install script and README. HTTPS and in-app scanning are a second phase.
