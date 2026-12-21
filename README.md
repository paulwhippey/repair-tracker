# Repair Tracker

A small, self-hosted web app for buying, repairing and selling on electronic items. It tracks each repair, keeps a searchable repair log, controls component stock and shows the profit on every item.

> **Status: early development, in daily use on a home network.** Everything described below is built and tested. Printed barcode labels have been checked on the P21 and scan correctly. The newest changes (the reports page, backups to the local disk) still need installing on the host. See [What is next](#what-is-next).

The design favours clear, readable code over cleverness.

## What it does

- **Repair tracking.** Each item moves through: acquired, diagnosing, waiting for parts, repaired, listed, sold or scrapped. A stage bar across the top of the item page shows where it is and when each stage began.
- **Profit tracking.** Purchase price, parts cost (taken from stock used), fees and sale price give the profit per item and in total. A scrapped item counts as a loss.
- **Reports.** Money in and out, profit, parts bought and used, and repairs per month for a chosen year, with charts and CSV downloads.
- **Repair log.** Notes and photos for each repair, searchable by make, model, fault or component, so a past fix is easy to find. Every status change is listed on the item page with who made it.
- **Stock control.** Components with part number, description, package, location, quantity and reorder level. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
- **PDF library.** Schematics and datasheets are uploaded once, tagged and viewed in the browser. Repairs and components link to a document, with an optional page number.
- **Labels and scanning.** Labels (14 x 40 mm, for a Nelko P21 printer) for items and stock bins, with the Item ID or part number in large type and a Code 128 barcode beneath. A Print label button sends the label straight to the printer over Bluetooth from the host, or you can save the picture and print it from the Nelko app. A USB barcode scanner types the code into the search box or the Scan page, which opens the item or part.
- **Search and export.** A search box on every page finds items, repair log entries, components and documents, and part of a word is enough. Lists sort by clicking a column heading, and the Items list filters by status, make and date and shows 50 at a time. Items, components and stock history can be downloaded as CSV.
- **Branding and about.** A Config page lets you add a logo to the sign-in page and make the browser tab icon (favicon) from a PNG, and shows the licence and copyright.
- **HTTPS.** The installer can put Caddy in front of the app with its own certificate authority, so the sign-in is encrypted. The Config page offers the certificate and says how to trust it.
- **Host status.** A page, a warning banner and a command show disk space, memory, temperature, updates and backup state for the host.
- **Disk health.** The Host page shows what each disk says about its own health (SMART), from a small timer that runs as root.
- **Two user accounts.** Every change records who made it and when.
- **Backups.** An automatic backup after each boot to a folder on the host's disk, checked with checksums, with a restore script and a warning in the app if a backup fails or is overdue. Each backup can also be copied to a second folder, such as a USB disk. An uninstall script removes it all, keeping the data unless told otherwise.

## How it is built

| Area | Choice |
|---|---|
| Language and framework | Python and Flask |
| Database | SQLite |
| Front end | Server-rendered HTML. No JavaScript and no npm. Charts are SVG drawn by the server |
| Host | Ubuntu 24.04 LTS on an Intel NUC (NUC5i3RYK), run by gunicorn under systemd, from Ubuntu's own packages |
| HTTPS | Caddy from Ubuntu's packages, with its own certificate authority, turned on by `install.sh --https` |
| Labels | Pillow and a small Code 128 encoder in the project |
| Backups | A folder on the host's disk (`/var/backups/repair-tracker`), last 10 generations kept |

Dependencies are kept to a minimum. Ubuntu `apt` packages are used where possible, and anything from PyPI is pinned. This keeps supply chain risk and maintenance low.

## Security approach

The app is for use on a home network only and is not meant to be exposed to the internet. Controls include hashed passwords, login rate limiting, CSRF protection, restricted uploads, a host firewall, key-only SSH, a sandboxed service account and automatic Ubuntu security updates. Backups are on the same disk as the data, so they should be copied elsewhere now and then. The full threat table is in the [design](docs/design.md#5-security-design).

## Documentation

- [Scope](docs/scope.md): what it does, what is next, what is out, decisions and success criteria.
- [Installing on the host](docs/install.md): the installer, the firewall, making the first backup and testing a restore.
- [Design](docs/design.md): architecture, data model, key flows, security, deployment, backup and testing.

## What is next

1. Make a backup on the host, test a restore, and copy the backups off the host's disk.

Nothing else is proposed at the moment. See [scope.md](docs/scope.md#what-is-next).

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


The database and a generated session secret are kept in the `instance/` folder, which is not committed. Accounts are made from the command line, since there is no sign-up page.

### Made-up data for trying it out
```
. .venv/bin/activate
python3 scripts/load_test_data.py --reset                 # 36 items, 15 parts, 4 documents, 18 months of history
REPAIR_TRACKER_INSTANCE=instance-demo flask --app repair_tracker run
```
This goes into `instance-demo/`, not `instance/`, so it never mixes with real data. Sign in as `alice` or `bob` with the password `test-password-123`. The dates are spread over the last 18 months, so the Reports page has something to show, some parts are below their minimum, and items sit at every status. The same `--seed` gives the same data. It will not add to a database that already has items, and refuses folders under `/var`, `/opt` or `/etc`. It is a development helper and is not installed on the host.

To install it on the Ubuntu host as a service, with a firewall and backups, see [docs/install.md](docs/install.md).

## Acknowledgements

The Nelko P21 protocol notes come from [merlinschumacher/nelko-p21-print](https://github.com/merlinschumacher/nelko-p21-print), a community reverse-engineering project.

## Licence

Released under the [MIT Licence](LICENSE). You are free to use, change and share it. It comes with no warranty.

## Project status and support

This is a hobby project, maintained when time allows. There are no support promises. Issues and suggestions are welcome, but replies may be slow. Because the app handles your own business data, back it up and test a restore before relying on it.
