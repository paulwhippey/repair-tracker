# Repair Tracker

A small, self-hosted web app for buying, repairing and selling on electronic items. It tracks each repair, keeps a searchable repair log, controls component stock and shows the profit on every item.

> **Status: design stage.** The scope and design are written. No application code exists yet. See [Roadmap](#roadmap).

It is also a learning project, so the design favours clear, readable code over cleverness.

## What it will do

- **Repair tracking.** Each item moves through: acquired, diagnosing, waiting for parts, repaired, listed, sold or scrapped.
- **Profit tracking.** Purchase price, parts cost (taken from stock used), fees and sale price give the profit per item and in total.
- **Repair log.** Notes and photos for each repair, searchable by make, model, fault or component, so a past fix is easy to find.
- **Stock control.** Components with part number, package, location, quantity and minimum level. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
- **PDF library.** Schematics and datasheets are uploaded once, tagged and viewed in the browser. Repairs and components link to a document, with an optional page number.
- **Labels and scanning.** QR labels (14 x 40 mm, for a Nelko P21 printer) for bins and items. A phone camera reads them.
- **Two user accounts.** Every change records who made it and when.
- **Encrypted backups.** An automatic backup after each boot to an encrypted USB stick, with a restore script.

## How it is built

| Area | Choice |
|---|---|
| Language and framework | Python and Flask |
| Database | SQLite |
| Front end | Server-rendered HTML. No npm and no JavaScript build step |
| Host | Ubuntu (newest LTS), started at boot by systemd |
| HTTPS | Caddy with a local certificate authority, planned for a later phase |
| Backups | LUKS-encrypted ext4 USB stick, last 10 generations kept |

Dependencies are kept to a minimum. Ubuntu `apt` packages are used where possible, and anything from PyPI is pinned with hashes. This keeps supply chain risk and maintenance low.

## Security approach

The app is for use on a home network only and is not meant to be exposed to the internet. Controls include hashed passwords, login rate limiting, CSRF protection, restricted uploads, a host firewall, key-only SSH, a sandboxed service account and automatic Ubuntu security updates. Backups are kept offline except while they run, so ransomware on the network cannot reach them. The full threat table is in the [design](docs/design.md#5-security-design).

## Documentation

- [Scope](docs/scope.md): what is in and out, decisions and success criteria.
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
| 8 | HTTPS with Caddy and in-app camera scanning |

Phases 1 to 7 give a working first version over plain HTTP on the home network. Phase 8 adds the in-app scanner, which needs HTTPS.

## Getting started

Not available yet. Install and backup instructions will be added when phase 7 is complete.

## Licence

Released under the [MIT Licence](LICENSE). You are free to use, change and share it. It comes with no warranty.

## Project status and support

This is a hobby project, maintained when time allows. There are no support promises. Issues and suggestions are welcome, but replies may be slow. Because the app handles your own business data, back it up and test a restore before relying on it.
