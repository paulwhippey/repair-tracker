# Repair Tracker: Scope

Status: version 1.0, complete. Everything in "What it does" is built and covered by automated tests, and the app is in daily use on the host with HTTPS. Printed barcode labels have been checked on the P21 and scan correctly, with no clipping. See [CHANGELOG.md](../CHANGELOG.md).

## Purpose

A small web app on a Linux host to track electronic items bought, repaired and sold on, keep a searchable repair log, control component stock and show profit per item. The design favours clarity over cleverness.

## Users

Two people, each with their own login. Every change records who made it and when. Both have the same permissions. Use is from the home network only, from the workshop iMac (with a USB barcode scanner) and a laptop.

## What it does

### Items and repairs

- **Status flow.** Items move through: acquired, diagnosing, waiting for parts, repaired, listed, sold, scrapped. The status is changed from a drop-down on the item page, which offers only the moves the flow allows. An item waiting for parts can go back to diagnosing or be scrapped. There is no owner field, because the items belong to the user.
- **Item ID.** Each item has an Item ID in the form YYYYMMDDSSSS (the date acquired, then a number that counts up through that day's items). It is the number marked on the item, to check that a buyer has returned the same one. The app suggests the next free number, a number from a spreadsheet can be typed in, and no two items can share one. The `R-0001` code stays as the app's own short code.
- **Required details.** An item cannot be saved without a make, a model and either a serial number or a tick in "This item has no serial number". It also records a free text description of the repair seal fitted to it, so a buyer tampering with a sold item can be spotted.
- **Stage bar.** A display-only bar of arrow-shaped stages across the top of the item page (Acquired, Diagnosing, Repaired, Listed, Sold) shows where the item is. Finished stages are ticked and show the date they were entered, and the current one shows how long the item has been there. Waiting for parts is an amber hold on the Diagnosing stage. A scrapped item shows the bar greyed out with a red Scrapped marker. Nothing on the bar can be clicked. Behind it is a status history table, with a `check-history` command that checks it. A Status history panel on the item page lists every change, oldest first, with who made it and when.
- **Item page.** The item's details sit in a panel down the left. On the right are Repair seal and Photos, then Documents and Label. Parts used, Status history and the Repair log run across the full width of the page, below the details panel as well. Photos are shown as small thumbnails, made when the photo is uploaded, and link to the full size picture, which opens in a new tab. Links that open a PDF open in a new tab too.
- **Repair log.** Notes and photos per item. Status changes, parts used and linked documents add entries automatically. Entries are never edited or deleted.
- **Deleting a photo.** A photo can be deleted from the item page, after a confirmation page. The picture file is kept if another photo uses the same file. The deletion goes in the activity log, not the repair log.

### Money

- **Profit per item.** Sale price, less purchase price, fees and the cost of parts used. Parts cannot be changed once an item is sold or scrapped.
- **Scrapped items.** A scrapped item is a loss: its purchase price and parts used count against the totals, not its fees. A single item's profit is unchanged.
- **Reports.** The Reports page (`/reports`) shows, for a chosen year: money in and out by month, profit by month, parts bought and used by month with a ranking of parts used and a list of parts not used, and items acquired, repaired and sold per month with average days to repair and to sell. Each has a chart, a table and a CSV download. A panel shows where things are now and the all-time totals.
- **How the reports count.** Money in is the sale price, in the month sold. Money out is the purchase price in the month acquired, fees in the month sold, and parts in the month bought (stock received, not opening stock). Profit uses the cost of parts when used. Months are UK months. Charts are drawn by the server as SVG, with no charting library and no JavaScript.

### Stock

- Components with part number, description, package, location, quantity, reorder level and average cost. All of part number, description, package and location are required.
- The Receive stock form takes a Quantity and a Price each (in pounds, held to the penny), and updates the average cost.
- Using a part on a repair deducts it from stock and records the cost at that moment. Stock cannot go below zero.
- A low-stock list shows what to reorder, with a count on the Reports page.
- A component can be deleted only if it was never used on a repair. Its own stock movements and document links go with it. One that has been used cannot be deleted, so the history of a finished repair stays whole.
- Every change writes a stock movement, and a `check-stock` command checks that quantities equal their movements.

### Documents

- Schematics and datasheets (PDF, up to 50 MB) are uploaded once, given a title and tags, and opened in the browser's own PDF viewer.
- Items and components link to a document, with an optional page number and note. Linking a document to an item adds an entry to its repair log.
- A document can be deleted, after a confirmation page. Its links and its file go. The repair log keeps the text of any notes that pointed at it, without the link, and each item it was linked to gets a log line saying it was deleted.

### Labels and scanning

- Labels for items and stock bins, sized 14 x 40 mm for the Nelko P21. An item's label has its 12 digit Item ID in large type with a Code 128 barcode of it beneath. A component's has the part number in large type and a barcode of its `C-` code.
- The app produces the image as it reads (320 x 96 pixels). The Label box on an item or stock page holds its heading and the picture, and a Print label button once a printer is set up. The button sends the label straight to the printer. Without a printer, save the picture and print it from the Nelko app. The picture's own address also offers it as a download if `?download=1` is added.
- **Label printer.** The Nelko P21 prints over Bluetooth from the host. The printer is paired with the host once, and its address and print darkness are saved in a Label printer panel on the Config page. A Check the printer button reports whether it is ready and its battery, and prints nothing. A printer that is not ready (lid open, no labels, too hot) is explained in plain words. Only one label prints at a time. It cannot be used from a Mac, which has no way to open the connection, and there the button is not shown.
- A USB barcode scanner types the code into the search box and presses Enter. An Item ID, an `R-` code or a `C-` code opens that record. A code that matches nothing says so. Anything else is an ordinary search.
- The Add and Edit forms for items and components, and the receive-stock and stock-check forms, ignore Enter, so a scan into a field does not save the form.

### Search, lists and export

- A search box on every page covers Item IDs, makes, models, serial numbers, faults, seal details, repair logs, part numbers, component details and document titles and tags. Words can be part of a word. Results are grouped and highlighted.
- The Items, Stock and Documents lists sort by clicking a column heading, in both directions, and keep their filters. Until a heading is clicked each list keeps its usual order.
- The Items list can be filtered by status, by make (from a drop-down of the makes in use, ignoring capitals and accents) and by a range of dates acquired. It shows 50 items at a time with Previous and Next links. Filtering and sorting happen before paging, so a sort covers every item and not just the page shown.
- CSV export of items, components and stock movements, for spreadsheets.

### Config and branding

- **Config page** (`/config`, from a link in the header). It has the colour scheme, the sign-in logo, the favicon, the label printer, the HTTPS certificate, an About panel and a link to the Host page.
- **Colour scheme.** Choose one of seven schemes (Slate, the original, Blue, Teal, Green, Purple, Burgundy or Charcoal) on the Config page. It changes the header, buttons, highlights, tags and page background, for everyone who signs in and on the sign-in page. Colours that carry meaning, such as green for done and red for a loss, do not change. Every scheme keeps text readable (at least 4.5 to 1 contrast). It is a setting in the database, so it is backed up.
- **Sign-in logo.** Upload a JPEG, PNG or WebP picture of up to 2 MB, and it is shown above the sign-in form. It is shrunk to fit inside 600 x 300 dots, and a clear background is kept. It can be replaced or removed. Anyone who can reach the app can see it, because the sign-in page is shown before anyone signs in. It is stored in the database, so it is backed up.
- **About.** The licence (MIT) and copyright line, with the full licence text to read, what this copy runs on (Python, Flask, Pillow, SQLite and database versions), and the main parts the app is built with and their licences.
- **Favicon.** Upload a PNG on the Config page and the app makes the browser tab icon from it (16, 32 and 48 dots in an ICO, and a 192 dot PNG). It needs to be at least 48 dots on its longest side, and a picture that is not square is centred on a clear square. It can be replaced or removed. Like the logo it is public and stored in the database, so it is backed up.
- **Sign-in page.** The form is in a card centred on the page, with any messages inside it.
- **Secure connection.** The Config page says whether the page was loaded over HTTPS, and, once HTTPS is on, offers the certificate to download with steps for trusting it in Firefox and in Safari or Chrome on a Mac.

### Administration

- **Host status.** A Host page (`/host`, linked from the Reports page) shows how the host is doing: the disk holding the data and the one holding the backups, memory and swap, load, temperature, uptime, whether a restart is needed, updates waiting, the last backup and how many are kept, and the size of the database, photos and backups. Each line has a status in words (OK, Warning or Problem). Disk space warns at 85% full and shows a problem at 95%. Memory warns at 10% available and shows a problem at 5%. Temperature warns at 80 °C and shows a problem at 95 °C. If the backups are on the same disk as the data, it says so. A Disk health section shows what each disk says about itself (SMART). A disk that says it is failing is a problem, and replaced, unreadable or waiting sectors, a worn-out or low-spare NVMe disk and media errors are warnings. A check more than 30 days old is a warning. The figures come from a small root timer that writes a file, because reading them needs root. Serial numbers are not shown.
- **Warning banner.** When the disk or memory is short, the host is hot, or a restart is needed, a banner at the top of every page says so, with a link to the Host page. A failed or overdue backup keeps its own banner. The host banner can be turned off with `REPAIR_TRACKER_HOST_BANNER=0`.
- `repair-tracker-admin host-status` prints the same figures in a terminal, and `--check` exits with an error if anything is at warning level, for scripts.
- `repair-tracker-admin` runs the app's commands on the host: `create-user`, `check-stock`, `check-history`, `reindex-search`, `delete-item` and `host-status`.
- `delete-item` removes an item made by mistake, with its repair log, photos, status history and parts used. It takes the item's `R-` code or Item ID and the name of the person doing it, offers a dry run, and asks for the Item ID to be typed before deleting. The parts go back into stock. The web app cannot delete items, because that would remove money records.

### The host

- **Start on boot.** The app starts automatically after boot and restarts if it fails, from a systemd service in a sandbox. An install script sets this up on Ubuntu 24.04 and can be run again to upgrade.
- **Backups.** An automatic backup shortly after each boot (and daily while the host stays on) to a folder on the host's local disk, `/var/backups/repair-tracker`. The newest 10 are kept, everything has a checksum, and the restore script checks a backup before changing anything. A restore can be tried without touching live data. A warning appears at the top of every page when a backup fails or is overdue.
- **Second backup copy.** Each backup can be repeated into a second folder, such as a mounted USB disk, with its own set of generations. It is refused if the folder is missing, is not a mount point (unless allowed), or is the same as the first. A failure of the second copy shows as a failed backup.
- **Uninstall.** `repair-tracker-uninstall` removes the program, services, commands and settings, and puts back the Caddyfile that was there before. It keeps the data and backups unless it is told to delete them, and then asks for a phrase to be typed. A `--dry-run` shows the plan.
- **HTTPS.** `install.sh --https NAME` puts Caddy in front of the app, with its own certificate authority. The app then listens on the host only, the session cookie is secure-only, and a week-long HSTS header is sent. Ports 443 and 80 are opened to the home network, and the app's own port is closed.
- **Hardening.** A firewall, key-only SSH where a key exists, the app confined to its own user and folder, and automatic security updates.
- **Sign-in.** After signing in the app opens the Items list. A visitor sent to sign in from a particular page goes back to that page. The site's address (`/`) opens the Items list.

## After installing
Done once, on the host, before relying on it.
| # | What | Why |
|---|---|---|
| 1 | Run `check-history`, make a backup, test a restore, and set `BACKUP_COPY_DIR` to a second disk | Backups on the same disk as the data do not survive that disk failing |
| 2 | Run `repair-tracker-uninstall --dry-run` once to see what it would remove | It does nothing in a dry run, and it is better to know the plan before it is needed |
No further features are planned. Ideas go here before they are agreed.
## Out of scope

- Public internet access.
- Owner or customer records, invoicing, or marketplace integration.
- Making scanned PDFs searchable by their text. Search is by title and tag.
- Printing to any printer other than the Nelko P21.
- Phones and small screens. The web app is used from the workshop iMac and a laptop, and pages are designed for a wide desktop screen (up to 88rem).
- More than two users, or different permission levels.
- Unit costs finer than a penny.

## Constraints and decisions

| Decision | Choice | Reason |
|---|---|---|
| Interface | Web app in a browser | Nothing to install |
| Language and framework | Python and Flask | Familiar language, small, easy to read |
| Database | SQLite | Single file, no server, easy to back up |
| Front end | Server-rendered HTML, no JavaScript, no npm | Removes the JavaScript supply chain risk, and the app's security policy blocks inline scripts and styles |
| Dependencies | Ubuntu apt packages where possible, pinned PyPI otherwise | Security updates arrive automatically |
| Operating system | Ubuntu 24.04.5 LTS (Python 3.12.3) | Long security support. Matches the Ubuntu 24.04 runner used by CI |
| Backup target | A folder on the host's local disk | Simple, with nothing to plug in. It does not protect against the disk failing, so the folder should be copied elsewhere now and then |
| Scanning and labels | USB scanner in keyboard mode, Code 128 labels | A barcode of just the code fits a 14 x 40 mm label, and the scanner needs no app changes beyond the search box |
| Barcode encoder | Written for the project (`barcode.py`) | About 60 lines, so no barcode dependency |
| Charts | Server-drawn SVG | No JavaScript library to maintain |
| HTTPS | Caddy from Ubuntu's packages with its own local certificate authority, turned on with `install.sh --https ronalson.local` | The sign-in is plain text on the home network without it. No public authority signs for a `.local` name. Each computer trusts the authority once |
| Network | Guest wifi separate from the main network, managed on the router | Keeps visitors away from the host |
| Label printing | Direct over Bluetooth from the host using our own small module, with the image download as the fallback | The browser cannot reach a Bluetooth Classic device. Avoids depending on a third-party script |

## Assumptions to confirm

- The Nelko P21 prints at 203 dpi with a 96-dot (12 mm) wide head, so a 14 x 40 mm label is a 96 x 320 pixel image. This comes from a community reverse-engineering project (merlinschumacher/nelko-p21-print), not from Nelko. Labels printed from it came out correctly.
- The host is an Intel NUC5i3RYK (i3 CPU, 8 GB RAM, 111.8 GB SSD) running Ubuntu 24.04.5 LTS with Python 3.12.3. The CMOS battery has been replaced, so the clock should survive power-off.
- The host is powered on only when needed, so backups run at boot, not on a schedule.
- The barcode scanner supports keyboard mode and Code 128, and sends Enter after each scan. Current iMacs have USB-C ports only, so check the scanner's connector.
- The smallest Code 128 size that prints and scans reliably on the P21 is 2 dots a bar (0.25 mm). Labels printed at that size scan correctly.

## Success criteria

- A repair can be created, annotated, linked to a datasheet, completed and sold, with the profit shown correctly.
- Using a part reduces stock by the right amount, and never takes it below zero.
- The app and backup both work after a cold boot with no manual steps beyond installing.
- A restore from a backup folder onto a fresh host is tested once and works.
- The app is not reachable from the guest network.
- Scanning a printed label with the scanner opens the right item or component, first time. Confirmed for barcodes on the P21.
- The Reports page totals match the profit on the item pages and in the CSV export.
