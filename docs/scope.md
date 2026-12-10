# Repair Tracker: Scope

Status: draft for future work. Nothing has been built.

## Purpose

A small web app on a Linux host to track electronic items bought, repaired and sold on, keep a searchable repair log, control component stock and show profit per item. It is also a learning project, so the design favours clarity over cleverness.

## Users

Two people, each with their own login. Every change records who made it and when. Both have the same permissions. Use is from the home network only.

## In scope

1. Repair tracking. Items move through: acquired, diagnosing, waiting for parts, repaired, listed, sold, scrapped. There is no owner field, because the items belong to the user.
2. Profit tracking. Per item: purchase price, parts cost (from stock used), fees and sale price, giving profit. Totals across all sold items.
3. Repair log. Notes and photos per item, searchable by make, model, fault or component.
4. Stock control. Components with part number, description, package, location, quantity, minimum level and average cost. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
5. PDF library. Schematics and datasheets uploaded once, tagged, and opened in the browser's built-in viewer. Repairs and components link to a document, with an optional page number.
6. Labels. QR labels for stock bins and items, sized 14 x 40 mm for the Nelko P21. The app produces a 96 x 320 pixel image that can be downloaded and printed from the Nelko app. A later step adds a Print label button that sends the label to the P21 over Bluetooth from the host.
7. Scanning. The phone's normal camera app reads QR codes from the first version. In-app camera scanning on iPhone and Android follows once HTTPS is in place.
8. Start on boot. The app starts automatically and restarts if it fails.
9. Backups. An automatic backup shortly after each boot to an encrypted USB stick, with generations, a restore script and a warning when the stick is missing.
10. Security hardening appropriate to a home network.
11. CSV export of items, components and stock movements.

## Out of scope for the first version

- Public internet access.
- Owner or customer records, invoicing, or marketplace integration.
- Making scanned PDFs searchable by their text. Search is by title and tag.
- Printing to any printer other than the Nelko P21.
- A mobile app. The web app is used from a phone browser.
- More than two users, or different permission levels.

## Constraints and decisions

| Decision | Choice | Reason |
|---|---|---|
| Interface | Web app in a browser | Works on the host, phones and laptop with nothing to install |
| Language and framework | Python and Flask | Familiar language, small, easy to read |
| Database | SQLite | Single file, no server, easy to back up |
| Front end | Server-rendered HTML, no npm | Removes the JavaScript supply chain risk |
| Dependencies | Ubuntu apt packages where possible, pinned and hashed PyPI otherwise | Security updates arrive automatically |
| Operating system | Ubuntu, newest LTS release | Long security support |
| Backup target | LUKS-encrypted ext4 USB stick | Encrypted and kept offline except during backup |
| HTTPS | Later phase, Caddy with a local certificate authority | Needed for in-app camera scanning |
| Network | Guest wifi separate from the main network, managed on the router | Keeps visitors away from the host |
| Label printing | Direct over Bluetooth Classic using our own small module, with image download as the fallback | Avoids depending on a third-party script |

## Assumptions to confirm

- The Ubuntu version on the host (`lsb_release -a`).
- The Nelko P21 prints at 203 dpi with a 96-dot (12 mm) wide head, so a 14 x 40 mm label is a 96 x 320 pixel image. This comes from a community reverse-engineering project (merlinschumacher/nelko-p21-print), not from Nelko. Verify by printing one test label.
- The host is a Beelink SER3 mini PC with built-in Bluetooth. Check with `bluetoothctl list` once Ubuntu is installed.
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
