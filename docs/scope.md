# Repair Tracker: Scope

Status: phases 1 to 7 and 11 to 13 are built and tested, and phases 1 to 7 are deployed on the host. Phase 10 (see "Planned changes" below) is agreed in outline but not started. Where the planned section conflicts with the in-scope list, the planned section is the newer decision.

## Purpose

A small web app on a Linux host to track electronic items bought, repaired and sold on, keep a searchable repair log, control component stock and show profit per item. It is also a learning project, so the design favours clarity over cleverness.

## Users

Two people, each with their own login. Every change records who made it and when. Both have the same permissions. Use is from the home network only.

## In scope

1. Repair tracking. Items move through: acquired, diagnosing, waiting for parts, repaired, listed, sold, scrapped. The status is changed from a drop-down on the item page, which offers only the moves the flow allows, including waiting for parts and scrapped. A stage bar above it shows where the item is, and is for looking at only. There is no owner field, because the items belong to the user. Each item has an Item ID in the form YYYYMMDDSSSS (the date acquired, then a number that counts up through that day's items), which is the number marked on the item to check that a buyer has returned the same one. The app suggests the next free number, an existing number from a spreadsheet can be typed in, and no two items can share one. The R-0001 code stays as the app's own short code. Each item records its serial number and a free text description of the repair seal fitted to it, so a buyer tampering with a sold item can be spotted.
2. Profit tracking. Per item: purchase price, parts cost (from stock used), fees and sale price, giving profit. Totals across all sold items. Scrapped items are not in the totals. Parts cannot be changed once an item is sold or scrapped.
3. Repair log. Notes and photos per item, searchable by make, model, fault or component.
4. Stock control. Components with part number, description, package, location, quantity, minimum level and average cost. Using a part on a repair deducts it from stock. A low-stock list shows what to reorder.
5. PDF library. Schematics and datasheets uploaded once (up to 50 MB each), given a title and tags, and opened in the browser's built-in viewer. Repairs and components link to a document, with an optional page number. Linking a document to a repair adds an entry to its repair log.
6. Labels. (Phase 10 replaces the QR code with a Code 128 barcode.) QR labels for items and stock bins, sized 14 x 40 mm for the Nelko P21. Each shows a QR code, the Item ID or part number in large type, the code, and the make and model or the location. The app produces the image as it reads (320 x 96 pixels) and turned a quarter turn either way (96 x 320 pixels), to download and print from the Nelko app. A later step adds a Print label button that sends the label to the P21 over Bluetooth from the host.
7. Scanning. (Phase 10 drops phone scanning and adds a USB scanner on the iMac.) The phone's normal camera app reads the QR codes, which open the item or component. The address in the code comes from a base URL setting. In-app camera scanning on iPhone and Android follows once HTTPS is in place.
8. Start on boot. The app starts automatically after boot and restarts if it fails, from a systemd service in a sandbox. An install script sets this up on Ubuntu 24.04 and can be run again to upgrade.
9. Backups. An automatic backup shortly after each boot (and daily while the host stays on) to a folder on the host's local disk (changed from an encrypted USB stick), with the newest 10 kept, checksums on everything, a restore script that checks the backup before changing anything, a way to test a restore without touching live data, and a warning at the top of every page when a backup fails or is overdue.
10. Security hardening appropriate to a home network: a firewall, key-only SSH where a key exists, the app confined to its own user and folder, and automatic security updates.
11. Search from a box on every page, across Item IDs, makes, models, serial numbers, faults, seal details, repair logs, part numbers, component details and document titles and tags. Words can be part of a word. Results are grouped and highlighted.
12. CSV export of items, components and stock movements, for spreadsheets.

## Planned changes (agreed in outline, not started)

These were agreed in conversation after the first version was deployed. The design detail is in section 11 of `design.md`. Suggested order: 10, then 11, 12 and 13. Phase 11 does not depend on the scanner and could go first.

| Phase | Change | Replaces or adds |
|---|---|---|
| 10 | Barcode labels and a USB barcode scanner on the workshop iMac. Labels carry a Code 128 barcode of the code, with the Item ID printed large. Typing or scanning an Item ID, `R-` code or `C-` code into the search box jumps straight to that record. | Replaces QR labels (item 6) and phone scanning (item 7). Removes the base URL setting and the `segno` package. |
| 11 | **Built.** Sortable lists. Click a column heading on the items list to sort, with make and model in separate columns. | Adds to the items list. Stock and document lists get the same. |
| 12 | **Built.** A stage bar along the top of the item page, like a Dynamics business process flow, with a status history table behind it. | Adds a display-only bar above the status drop-down, which stays (item 1). |
| 13 | A reports page: money in, money out and profit per month, how often each part is used, and repairs per month. | Replaces the current home page at `/`, which becomes Reports, and takes over what that page shows now (counts by status, sold totals, low stock). Needs the status history from phase 12 for repair dates. |

Phase 8 (printing labels straight from the host over Bluetooth) is still optional and unchanged, apart from sending the new barcode image. Phase 9 (HTTPS) stays, but without in-app camera scanning.

### Signing in opens the Items list (built)

After signing in, the app opens the Items list. If someone was sent to sign in from a particular page, such as a scanned label's address or the Stock list, they go back to that page. The site's bare address (`/`) counts as no particular page, so opening the site and signing in still ends at the Items list. The home page at `/` is now the Reports page (phase 13), reached from Reports in the top navigation. There is no "Repair Tracker" link at the top left any more.

### The item page is arranged in panels (built)

Below the stage bar and the status drop-down, the item page has the item's details in a panel down the left, with the rest in panels on the right. The left panel holds two parts: Item (Item ID, code, make, model, serial number, fault, date acquired) and Money (purchase price, fees, parts, total cost, and once sold, the sale and the profit). On the right, in two columns, are Repair seal and Photos, then Documents and Label. Parts used and the Repair log run the full width below them. Nothing was added or removed, only moved.

Links that open a photo or a PDF open in a new browser tab, so the item page stays where it is. That covers the photo thumbnails, the document links on item and component pages, the "Open" link in the repair log, and "Open PDF" on a document's own page. Links that save a file, and ordinary links between pages, stay in the same tab.

### Phone use is no longer a goal

The app will be used from the workshop iMac, with a USB barcode scanner (keyboard mode, Code 128 support) plugged into it. Phone camera scanning is dropped, because a QR code holding a web address will not fit a 14 x 40 mm label well. Photos are not uploaded from a phone. New pages are designed for a desktop screen. The existing layout is left as it is, and nothing is removed from it for the sake of it.

### Details of each planned change

1. **Barcode labels and scanner (phase 10).**
   - The scanner types the code and presses Enter, like a keyboard. The label holds the code only, not a web address.
   - Item labels: the 12 digit Item ID in large type, with a Code 128 barcode of the Item ID beneath. Component labels: the part number in large type, with a barcode of the `C-` code. There is no room for a make and model line.
   - The search box takes an exact Item ID, `R-` code or `C-` code and opens that record straight away. Anything else is searched as now.
   - The first step is a test label with several barcode sizes, so the smallest size the scanner reads reliably can be found before anything else changes.
   - Barcodes use only digits, `C` and a hyphen, which type correctly on any keyboard layout. Part numbers are not encoded.
2. **Sortable lists (phase 11). Built, not yet deployed.**
   - Items list: click a heading to sort ascending, click again for descending. The columns are Code, Item ID, Make, Model, Serial number, Status, Acquired, Sold, Price and Profit. Make and model are separate columns, and Sold, Price and Profit are new. Status sorts in workflow order, not alphabetically.
   - Until a heading is clicked the list is in the order it always had, newest item first.
   - Items with nothing in the sorted column (not sold yet, no serial number, no make) sort last in both directions. Profit is blank for items that are not sold, so unsold and scrapped items sort last. Ties are broken by Item ID. The status filter keeps working with the sort, and each keeps the other when changed.
   - Text sorts ignore capitals and accents.
   - The stock list is sortable by Code, Part number, Location, In stock and Average cost, and the document list by Title, Size and Added (which is a new column). The low-stock and tag filters keep working with the sort.
   - Not built, still only proposed: a filter by make and by date range, and paging of 50 items at a time with sorting applied before paging.
3. **Stage bar (phase 12). Built, not yet deployed.**
   - A display-only bar of five arrow-shaped stages across the top of the item page, pointing right to show the direction of the flow: Acquired, Diagnosing, Repaired, Listed, Sold. Finished stages are ticked, the current one is highlighted, and each shows the date it was entered. The current stage also shows how long the item has been there. Nothing on the bar can be clicked.
   - Waiting for parts is an amber hold on the Diagnosing stage, not a stage of its own, because an item goes from Diagnosing to Waiting and back to Diagnosing. While on hold the bar shows how long.
   - The status is changed with the drop-down directly below the bar, as before. It offers the current status and only the moves the flow allows, which include Waiting for parts and Scrapped. When Sold is a choice, it also asks for the sale price and date. A note under it warns that Scrapped is final. There is no drop-down once an item is sold or scrapped.
   - A scrapped item shows the bar greyed out, keeping the ticks it earned, with a red Scrapped marker and date at the end. A sold item shows every stage ticked.
   - Behind it is a status history table: every status an item has been in, who moved it and when. It was filled in for existing items from the activity log when the app was upgraded, and a command, `check-history`, checks that every item's history agrees with its status and with the flow. The reports page will use the same table for repaired dates.
4. **Reports page (phase 13).**
   - Money in, money out and profit for each month of a chosen year, as a chart and a table.
   - How often each part is used (times used, quantity and cost), including parts never used.
   - Repairs per month: items acquired and items sold, and, with the status history, items repaired and the average time to repair and to sell.
   - Every report can be downloaded as CSV. Charts are drawn by the server as SVG, with no charting library and no JavaScript.
   - Three definitions are still to be decided (see "Open decisions").

## Out of scope for the first version

- Public internet access.
- Owner or customer records, invoicing, or marketplace integration.
- Making scanned PDFs searchable by their text. Search is by title and tag.
- Printing to any printer other than the Nelko P21.
- Phone use. The web app is used from the workshop iMac. Phone camera scanning and photo upload from a phone are not goals, and new pages are not designed for narrow screens. The page is wide (up to 88rem) to suit a desktop screen.
- More than two users, or different permission levels.
- Deleting photos, documents or components. A mistaken upload stays for now.
- Unit costs finer than a penny.

## Constraints and decisions

| Decision | Choice | Reason |
|---|---|---|
| Interface | Web app in a browser | Nothing to install. Used from the workshop iMac and a laptop. Phones are no longer a goal (planned, phase 10) |
| Language and framework | Python and Flask | Familiar language, small, easy to read |
| Database | SQLite | Single file, no server, easy to back up |
| Front end | Server-rendered HTML, no npm | Removes the JavaScript supply chain risk |
| Dependencies | Ubuntu apt packages where possible, pinned and hashed PyPI otherwise | Security updates arrive automatically |
| Operating system | Ubuntu 24.04.5 LTS (Python 3.12.3) | Long security support. Matches the Ubuntu 24.04 runner used by CI |
| Backup target | A folder on the host's local disk | Simple, with nothing to plug in. Changed from an encrypted USB stick. It does not protect against the disk failing, so the folder should be copied elsewhere now and then |
| HTTPS | Later phase, Caddy with a local certificate authority | The sign-in is plain text on the home network without it. In-app camera scanning, which also needed it, is dropped |
| Scanning (planned) | USB barcode scanner in keyboard mode, Code 128 labels | Small labels cannot hold a QR code with a web address. A barcode of just the code is smaller, and the scanner needs no app changes beyond the search box |
| Charts (planned) | Server-drawn SVG | No JavaScript library to maintain, and the app's security policy blocks inline styles, which SVG attributes avoid |
| Network | Guest wifi separate from the main network, managed on the router | Keeps visitors away from the host |
| Label printing | Direct over Bluetooth Classic using our own small module, with image download as the fallback | Avoids depending on a third-party script |

## Open decisions

The first three were settled and built into the reports page (phase 13) as the defaults below.

| Question | Default |
|---|---|
| When do an item's fees count? Fees have no date of their own. | Decided: the month the item is sold, as they are selling fees |
| Do scrapped items count as a loss? Today they are left out of the profit totals, which makes profit look better than it is. | Decided: yes. Their purchase price and parts cost count as a loss in the month they were scrapped, not fees. Applied to the profit totals everywhere. A single item's profit is unchanged |
| Are parts counted as money out when bought (stock received) or when used on a repair? | Decided: show both, clearly labelled. Profit uses cost when used, as it does now. Opening stock is not counted as bought |
| Phase 12: should the status drop-down be removed once the stage bar is there? | Decided: no. The bar is display only, and the drop-down stays for changing status |
| Phase 10: should there be a dedicated Scan page with an always-focused field, as well as the search box? | Search box only to begin with. Add the page if scanning into the wrong field becomes a nuisance |

## Assumptions to confirm

- The Nelko P21 prints at 203 dpi with a 96-dot (12 mm) wide head, so a 14 x 40 mm label is a 96 x 320 pixel image. This comes from a community reverse-engineering project (merlinschumacher/nelko-p21-print), not from Nelko. Verify by printing one test label.
- The host is an Intel NUC5i3RYK (i3 CPU, 8 GB RAM, 111.8 GB SSD) running Ubuntu 24.04.5 LTS with Python 3.12.3. Updates have been applied, and `bluetoothctl` reports a Bluetooth controller. The CMOS battery has been replaced, so the clock should survive power-off.
- The host is powered on only when needed, so backups run at boot, not on a schedule.
- The barcode scanner (on its way) supports keyboard mode and Code 128, and sends Enter after each scan. Check the iMac's port type, as current iMacs have USB-C only.
- The smallest Code 128 size that prints and scans reliably on the P21 is not known yet. It is expected to be 2 dots a bar (0.25 mm). A test label settles it.

## Success criteria

- A repair can be created, annotated, linked to a datasheet, completed and sold, with the profit shown correctly.
- Using a part reduces stock by the right amount, and never takes it below zero.
- The app and backup both work after a cold boot with no manual steps beyond installing.
- A restore from a backup folder onto a fresh host is tested once and works.
- The app is not reachable from the guest network.
- Planned: scanning a printed label with the scanner opens the right item or component, and a label printed at the chosen size scans first time.
- The reports page totals match the profit on the item pages and in the CSV export.

## Effort

The first version (phases 1 to 7) is built. Each planned phase (10 to 13) is roughly one working session including tests and documentation. HTTPS (phase 9) and optional direct printing (phase 8) are separate.
