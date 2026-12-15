# Repair Tracker

A small, self-hosted web app for buying, repairing and selling on electronic items. It tracks each repair, keeps a searchable repair log, controls component stock and shows the profit on every item.

> **Status: early development.** Phases 1 to 7, 11 and 12 are done: login, items, the repair log, photos, the status flow, component stock, parts used, profit, the PDF library, search, CSV export, QR labels, sortable lists, a stage bar on each item, and the install, backup and restore scripts for an Ubuntu host. Those scripts have not yet been run on real hardware. See [Roadmap](#roadmap).

The design favours clear, readable code over cleverness.

## What it will do

- **Repair tracking.** Each item moves through: acquired, diagnosing, waiting for parts, repaired, listed, sold or scrapped.
- **Profit tracking.** Purchase price, parts cost (taken from stock used), fees and sale price give the profit per item and in total.
- **Repair log.** Notes and photos for each repair, searchable by make, model, fault or component, so a past fix is easy to find.
- **Stock control.** Components with part number, package, location, quantity and minimum level. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
- **PDF library.** Schematics and datasheets are uploaded once, tagged and viewed in the browser. Repairs and components link to a document, with an optional page number.
- **Search and export.** A search box on every page finds items, repair log entries, components and documents, and part of a word is enough. Items, components and stock history can be downloaded as CSV for a spreadsheet.
- **Labels and scanning.** QR labels (14 x 40 mm, for a Nelko P21 printer) for items and stock bins, showing the Item ID or part number in large type. Download the image and print it from the Nelko app. A phone camera reads the QR code and opens the item. Printing straight from the host over Bluetooth is planned. Phase 10 will replace the QR codes with Code 128 barcodes for a USB scanner, because a QR code holding a web address is too big for these labels.
- **Two user accounts.** Every change records who made it and when.
- **Backups.** An automatic backup after each boot to a folder on the host's disk, checked with checksums, with a restore script and a warning in the app if a backup fails or is overdue.

## How it is built

| Area | Choice |
|---|---|
| Language and framework | Python and Flask |
| Database | SQLite |
| Front end | Server-rendered HTML. No npm and no JavaScript build step |
| Host | Ubuntu 24.04 LTS on an Intel NUC (NUC5i3RYK), run by gunicorn under systemd, from Ubuntu's own packages |
| HTTPS | Caddy with a local certificate authority, planned for a later phase |
| Label printing | Nelko P21 over Bluetooth, using a small module based on a community-documented protocol |
| Backups | A folder on the host's disk (`/var/backups/repair-tracker`), last 10 generations kept |

Dependencies are kept to a minimum. Ubuntu `apt` packages are used where possible, and anything from PyPI is pinned with hashes. This keeps supply chain risk and maintenance low.

## Security approach

The app is for use on a home network only and is not meant to be exposed to the internet. Controls include hashed passwords, login rate limiting, CSRF protection, restricted uploads, a host firewall, key-only SSH, a sandboxed service account and automatic Ubuntu security updates. Backups are kept offline except while they run, so ransomware on the network cannot reach them. The full threat table is in the [design](docs/design.md#5-security-design).

## Documentation

- [Scope](docs/scope.md): what is in and out, decisions and success criteria.
- [Installing on the host](docs/install.md): the installer, the firewall, making the first backup and testing a restore.
- [Design](docs/design.md): architecture, data model, key flows, security, deployment, backup and the build plan.

## Roadmap

| Phase | Content |
|---|---|
| 1 | Project skeleton, database, users and login |
| 2 | Items, notes, photos and status flow |
| 3 | Components, stock movements, parts used and profit |
| 4 | PDF library and links |
| 5 | Search and CSV export |
| 6 | QR label images |
| 7 | Install script, systemd, firewall, backup and restore |
| 8 | Direct label printing over Bluetooth (optional) |
| 9 | HTTPS with Caddy |
| 10 | Code 128 barcode labels and a USB scanner (planned) |
| 11 | Sortable lists (done) |
| 12 | Stage bar and status history (done) |
| 13 | Reports page (done) |

Phases 1 to 7 give a working first version over plain HTTP on the home network. Phase 8 adds direct label printing and phase 9 adds HTTPS. Phases 11, 12 and 13 are done. Phase 10 is agreed but not started. It is described in `docs/design.md`, section 11, and `docs/scope.md`, "Planned changes".

## Running it locally for development

```
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
flask --app repair_tracker create-user yourname      # asks for a password of 12 or more characters
flask --app repair_tracker run                       # http://127.0.0.1:5000
pytest                                               # run the tests
flask --app repair_tracker check-stock                  # check the stock figures add up
flask --app repair_tracker check-history                # check each item's status history agrees
flask --app repair_tracker reindex-search               # rebuild the search tables if they ever seem wrong
```

Set `REPAIR_TRACKER_BASE_URL` to the address your phones use to reach the app, such as `http://nuc.local:5000`, so the QR codes on labels point at the right place. If it is not set, the address your browser is using is put in the codes.

The database and a generated session secret are kept in the `instance/` folder, which is not committed. Accounts are made from the command line, since there is no sign-up page.

To install it on the Ubuntu host as a service, with a firewall and backups, see [docs/install.md](docs/install.md).

## Acknowledgements

The Nelko P21 protocol notes come from [merlinschumacher/nelko-p21-print](https://github.com/merlinschumacher/nelko-p21-print), a community reverse-engineering project.

## Licence

Released under the [MIT Licence](LICENSE). You are free to use, change and share it. It comes with no warranty.

## Project status and support

This is a hobby project, maintained when time allows. There are no support promises. Issues and suggestions are welcome, but replies may be slow. Because the app handles your own business data, back it up and test a restore before relying on it.
