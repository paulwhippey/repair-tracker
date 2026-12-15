# Repair Tracker: Design

Version 0.4. Status: phases 1 to 7 are built and deployed, and phases 11 (sortable lists) and 12 (stage bar) are built. Section 11 describes agreed changes that are not yet built, and takes priority over older text where they conflict. See `scope.md` for what is in and out of scope.

## 1. Context

![System context](images/context.png)

Two users reach the app from phones and a laptop on the home network. (Planned in phase 10: use is from the workshop iMac with a USB barcode scanner, and phones are dropped. The diagram below shows the built system.) The app, its database and uploads sit on one Ubuntu host. A timer runs a backup after each boot to an encrypted USB stick. Labels can be printed from the host over Bluetooth, or saved as an image and printed from the phone using Nelko's own app.

## 2. Architecture

A single Flask application serves HTML pages. There is no separate API and no JavaScript build. Pages are rendered on the server with Jinja templates, and forms are normal HTML forms. Small amounts of plain JavaScript are allowed for the scanner, and any third-party script is downloaded once, checked and stored in the app folder.

| Part | Technology | Job |
|---|---|---|
| Web app | Flask, Jinja templates | Pages, forms, login, search |
| Data | SQLite in WAL mode | Items, stock, users, activity |
| Files | Folder outside the web root | Photos and PDFs, named by checksum |
| Web server | Gunicorn behind systemd | Runs the app, restarts on failure |
| HTTPS proxy | Caddy with a local CA | Phase 2. Terminates TLS |
| Backup | Shell script and systemd timer | Boot-time encrypted backup |
| Labels | `segno` for the QR code and Pillow for the drawing | Makes the label images. Both are on Ubuntu 24.04 as `python3-segno` and `python3-pil`. `segno` has no dependencies of its own |
| Printer link | Small Python module over Bluetooth Classic (RFCOMM channel 1) | Sends the label to the Nelko P21 from the host |

## 3. Data model

![Data model](images/er.png)

Decisions in the model:

- Money is stored as whole pence in integers, never floating point, so profit sums are exact.
- Profit for an item is sale price, minus purchase price, minus fees, minus the sum of quantity times unit cost on its parts used. It is calculated when displayed and not stored, so it can't drift out of step.
- `parts_used` stores the unit cost at the time of use. Changing a component's average cost later does not alter the profit on past repairs.
- Component quantity is kept as a column for speed, and every change also writes a `stock_movements` row. The movements are the history, and the column should always equal their sum. A check command compares the two.
- `activity` records who did what and when, for the "who did the work" requirement.
- Stock can never go below zero. The database refuses it as well as the code, so a bug cannot create negative stock.
- Unit costs are held to whole pence. A part that costs under a penny is held as 0p or 1p, which is a known limit and a small error on a repair worth several pounds.
- Each item has an Item ID, held in `item_ref`, in the form YYYYMMDDSSSS: the date acquired, then a 4 digit number that counts up through that day and starts again at 0001 the next day. It is the number marked on the physical item. When it is left blank the app takes the next free number for the date, inside the write lock, so two people adding items at once cannot get the same one. A number from an old spreadsheet can be typed in. It must be 12 digits with a real date at the front, and it must be unique, which the database enforces with a unique index and, because SQLite cannot add NOT NULL to an existing column, two triggers. The column is called `item_ref` because other tables use `item_id` for the link to an item's row number. The `R-0001` code is still used as the app's own short code. The old `name` column is kept and set to the make and model, or to the Item ID if both are empty, so existing links and logs keep working.
- Each item has a serial number and a free text `seal_details` field describing the repair seal. Both can be edited at any time, including after the sale, and the activity log records which fields an edit changed and who made it, though not the old text. If the old text matters, the change should be copied into a repair log entry too.
- The status is changed from a drop-down that shows the current status and offers only the moves the flow allows. The sale price and date fields appear when Sold is one of the choices. A stage bar above the drop-down shows where the item is, and is for looking at only (section 11.4).
- Parts can only be added to or removed from an item until it is sold or scrapped, so the profit recorded for a finished item cannot change afterwards. A part added by mistake is removed, which returns it to stock and writes a "returned" movement.
- Returned parts go back at the cost they were used at, and the component's average cost does not change. This is a small simplification.
- The repair log (`notes`) is never edited or deleted. Entries have a kind: a person's note, an automatic status entry, an automatic parts entry, or a document entry that links to a library document and page.
- The database also enforces the main rules itself with CHECK constraints: a sold item must have a sale price and date, statuses and reasons must be from the allowed lists, and money and quantities cannot be negative.
- Schema changes are numbered SQL files in `repair_tracker/migrations/`. Each records its own version as its last statement, so a change and the record of it succeed or fail together. SQLite cannot change a CHECK rule on an existing table, so a migration that needs to rebuilds the table and copies the rows over, as migrations 0003 and 0004 do for `notes`.
- Documents are stored once and identified by checksum, so the same PDF uploaded twice is one library entry. `document_links` connects a document to an item or a component, with an optional page number and a short note. A link points at one or the other, never both, and the same document, target and page cannot be linked twice.

### Item status flow

![Item status](images/item-status.png)

## 4. Key flows

### Using a part on a repair

![Use a part](images/use-part-sequence.png)

All the steps run in one database transaction that takes the write lock first (`BEGIN IMMEDIATE`). Taking the stock is a single statement that only succeeds if enough is held, so two people reaching for the last part at the same moment cannot both get it. If the stock is too low, nothing changes and the user sees an error. A test runs two connections against each other to check this.

### Documents

![Document upload and viewing](images/document-upload-sequence.png)

- The library holds PDFs only, up to 50 MB each. A file is accepted if it starts with the PDF header. It is stored under a name made from the hash of its contents, so the name a user gave it never reaches the disk.
- Each document has a title and tags. Tags are lower case and comma separated, and the library can be filtered by one tag. Full-text search arrives in phase 5.
- A document opens in the browser's built-in PDF viewer, optionally at a page using the `#page=N` link fragment. Desktop Chrome and Firefox honour it. Some mobile browsers, including Safari on iPhone, may ignore it, so the page number is also shown as text beside the link.
- Documents are linked from an item or a component, and each link can carry a page number and a note, for example "power supply, page 12". Linking a document to an item also adds an entry to the repair log with a link to it.
- The PDF is served only to signed-in users, with `X-Content-Type-Options: nosniff` and a content security policy that allows nothing. The policy does not use the `sandbox` option, because Chrome's PDF viewer refuses to run inside a sandboxed document. PDFs can contain scripts, and the browser's viewer is what contains them, so only upload files you trust.

### Labels and scanning

> This section describes the QR labels as built. Phase 10 replaces them with Code 128 barcodes and drops phone scanning. See section 11.2.

- Each item and component has a short code, such as `R-0042` or `C-0107`. The QR code holds a short web address, `{base address}/go/R-0042`. The `/go/` page looks the code up and redirects to the item or component. It also accepts the 12 digit Item ID, so `/go/202612010001` opens that item.
- The base address is the `REPAIR_TRACKER_BASE_URL` setting, for example `http://nuc.local:5000`, and later `https://repairs.home`. If it is not set, the address the browser is using is taken, which is wrong when the app is reached through an SSH tunnel as `localhost`. The setting is checked at start-up: it must be `http` or `https`, a host name and an optional port, with no path.
- Phase 6: the phone's normal camera reads the QR code and opens the page. A phone that is not signed in goes to the sign-in page and then on to the item.
- Phase 9: with HTTPS, an in-app scan button uses the phone camera. Android Chrome has built-in barcode detection. Safari on iPhone does not, so the app falls back to a JavaScript scanner library.
- The label is drawn the way it reads on the item, 320 dots wide and 96 high, which is 40 x 12 mm at the P21's 203 dpi, inside a 14 x 40 mm label. It is pure black and white, because the printer has no grey, and the PNG records 203 dpi. The QR code is on the left. To its right are the Item ID in large type, the `R-` code, and the make and model. Components show the part number, the `C-` code, and the location, or the description if there is no location. Text is shrunk to fit and then cut short with "...".
- The same label can be turned a quarter turn, clockwise or anticlockwise, to 96 wide and 320 high, which is the shape the printer is sent. Which turn the Nelko app or the printer wants is not known, so both are offered and a test label will show which is right.
- The QR code is made at the lowest error correction, which gives the smallest code. A typical address gives a 25 square code at 3 dots a square, about 0.37 mm. A longer base address makes a bigger code with smaller squares. Below 3 dots a square the app refuses and says so, since the printed code would not scan reliably. The quiet border round the code is 2 squares, not the 4 the standard asks for, to save room, and it scans fine in practice.
- A real QR decoder (macOS's Vision framework) read back every label the running app produced, flat and turned both ways. The automated tests cannot do this on every machine, so they check that every dot of every square is where the code says.

### Direct label printing

The P21 accepts a short sequence of text commands over Bluetooth Classic (RFCOMM channel 1): `SIZE`, `GAP`, `DENSITY`, `CLS`, `BITMAP` and `PRINT`. The image is sent as raw 1-bit data, 12 bytes per row for 320 rows, where a 0 bit prints black. The protocol is documented by the community project merlinschumacher/nelko-p21-print. It is not official.

- A small module of our own, roughly 50 lines, implements this. The app does not depend on the project's script.
- A Print label button on an item or component sends the image to the printer. If the printer is not reachable, the user is offered the image download instead.
- The printer allows one Bluetooth connection at a time, so the app opens it only for the length of a print and closes it.
- The printer is paired with the host once, using the host's Bluetooth tools. The app runs as its own unprivileged user. Pairing needs an administrator, and printing is expected to work without root, as described by the project. Test this on the host.
- Printing is an optional phase. The rest of the app works without it.

### Search

![Search](images/search-sequence.png)

- Search uses SQLite's built-in FTS5 full-text search, so it needs no extra software. The app stops at start-up with a clear message if the Python in use has an SQLite built without FTS5. Ubuntu's own `python3` includes it.
- There is one search table for each of items, components and documents. An item's table holds its Item ID, make, model, serial number, fault and seal details, and also its whole repair log joined into one column. A search such as "marantz dry joint" can therefore match the make and a log entry together. Automatic log entries are included, so searching for a part number finds the repairs that used it. Component tables hold part number, description, package and location. Document tables hold the title and tags.
- Triggers on the real tables keep the search tables in step, so nothing in the app code has to remember to update them. Dropping and rebuilding a table drops its triggers, so any migration that rebuilds one of those tables must create them again. `flask --app repair_tracker reindex-search` rebuilds the search tables from the real data, and a test checks that the trigger-maintained index equals one built from scratch.
- What a person types is never given to the search engine as it stands, because its query language has operators that cause errors, and a stray quote would break the query. The text is cut into letters and digits, each word is quoted, and each is matched as the start of a word. So "2026" finds 202612010001 and "sn-123" finds SN-12345. Every word must match. Queries are limited to 100 characters and 8 words, and 50 results are shown for each kind.
- Results are ranked best first, with a match in the Item ID or serial number counting for more than one in the log. Matched words are highlighted. The snippet text is escaped piece by piece, so only the fixed highlight tags are markup and nothing typed into a note can become a tag.
- The text inside a PDF is not searched, only its title and tags.

### CSV export

- Three downloads: items, components and stock movements. Items include the costs and the profit, worked out by the same function the item page uses, and a test checks that the two agree.
- Money is plain numbers in pounds with no currency sign, so a spreadsheet can add them up. Times are UTC, as stored. The file starts with a byte order mark so that Excel reads it as UTF-8 and does not garble £ signs or accents.
- A spreadsheet treats a cell starting with `=`, `+`, `-` or `@` as a formula, so text from a field could run when the file is opened. Free text that starts with one of those gets a leading apostrophe. Numbers are left alone, so a stock change of -3 stays a number.

## 5. Security design

| Threat | Control |
|---|---|
| Visitor on wifi reaches the host | Guest wifi on the router. Host firewall (`ufw`) allows the app port only from the home network and SSH only from one address |
| Password guessing | Salted scrypt hashes, an account locks for 15 minutes after 5 failed logins, an unknown username gets the same message and timing as a wrong password, 8-hour session |
| Forged requests | CSRF token on every POST, checked for all routes by one test, and a session cookie marked HttpOnly and SameSite=Lax |
| A page left without a login check | The items, stock and documents pages check for a login in one place, and a test visits every route to confirm it |
| Malicious upload | Allow only JPEG, PNG, WebP and PDF, check the file header, size limits, store outside the web root under a hash name, serve only to signed-in users with a safe content type and `nosniff` |
| SQL injection | Parameterised queries only |
| Script injection | Jinja auto-escaping, a strict content security policy |
| App compromise | Own unprivileged user, no shell, read-only code owned by root, systemd sandbox (`NoNewPrivileges`, `ProtectSystem=strict`, no capabilities, limited sockets), and one writable folder |
| SSH attack | Key-only SSH, root login off, allowed only from the user's computer. The installer will not lock the person installing out |
| Eavesdropping on the network | HTTPS in phase 9. Until then the app is on the home network only |
| Supply chain | Few dependencies, apt packages where available, hash-pinned PyPI packages, no npm, manual updates |
| Unpatched system | `unattended-upgrades` for Ubuntu security fixes |
| Bluetooth printer | The P21 pairs without a PIN, so only a person in physical range could connect to it. The host's Bluetooth is not left discoverable, and the app only sends label print commands |
| Ransomware or disk failure | Offline encrypted backups with generations, checksums, a stick that is mounted only while a backup runs, second stick rotated, a restore that checks everything first and a way to test it without touching live data |
| A tampered backup stick | Restore verifies every checksum, and treats the manifest as untrusted input |

Residual risk: someone with root access to the host can read everything while it is running. The offline backups are the protection for that case.

## 6. Deployment

![Deployment](images/deployment.png)

The step-by-step guide is [install.md](install.md). The design decisions are:

- Hardware: Intel NUC5i3RYK with 8 GB RAM and a 111.8 GB SSD. Ubuntu 24.04.5 LTS, Python 3.12.3. Built-in Bluetooth is visible to `bluetoothctl`. The CMOS battery has been replaced.
- The app runs from Ubuntu's own packages: `python3-flask` 3.0.2, `python3-pil` 10.2, `python3-segno` 1.6.1 and `gunicorn` 20.1. They get security fixes through `unattended-upgrades`, so nothing from PyPI or npm has to be watched. The whole test suite is also run against exactly those versions of Flask, Werkzeug, Jinja2, click, itsdangerous, MarkupSafe, blinker and segno. Pillow is the exception, because 10.2 has no build for the development machine's Python, so Pillow 10.2 itself is checked only by running the tests on the host.
- Code is in `/opt/repair-tracker/app`, owned by root and read-only to the app. Data is in `/var/lib/repair-tracker`, created by systemd (`StateDirectory`) for the app's user and the only place the app can write. Settings are in `/etc/repair-tracker`.
- The app runs as `repairtracker`, a system user with no password, shell or home folder, under gunicorn with 2 workers. systemd restarts it if it fails, and stops trying after 5 failures in 5 minutes. The unit applies `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, kernel and control group protection, `RestrictAddressFamilies` limited to ordinary and local sockets, no capabilities and `UMask=0027`. A system call filter was left out, because it is the kind of setting that can break a program in ways that are hard to see until it is tried on the real host, and could be added later. Bluetooth printing in phase 8 will need `AF_BLUETOOTH` added.
- gunicorn is started with `--preload`, so the app, and therefore any database migration, runs once before the workers are created. A file lock in `db.migrate` also makes sure that two processes starting at the same time cannot both run a migration, because without it all but one would crash.
- The installer is `deploy/install.sh`. It can be run again to upgrade. It never overwrites settings, copies the database before an upgrade (the last three copies are kept), and has a `--dry-run` mode that prints every command and changes nothing. The firewall and SSH steps need explicit addresses, so it never guesses. Before the firewall is switched on it checks every open SSH session, and refuses if any of them would be cut off. The SSH rule is added before the firewall is enabled. Turning off SSH passwords is offered only when the login has a key to fall back on, and is checked with `sshd -t` and undone if that fails.
- The firewall is `ufw`: deny incoming, allow outgoing, SSH from one address and the app port from the home network.
- The host is powered on and off often. SQLite WAL mode and a clean service shutdown protect the data. A UPS is the only complete protection against sudden power loss.

## 7. Backup and restore

![Backup flow](images/backup-sequence.png)

- A systemd timer runs the backup 5 minutes after every start (`OnBootSec`) and then daily while the host stays on (`OnUnitActiveSec`). A monotonic timer is used because a calendar timer with `Persistent=true` would also fire at boot after a missed run and could make two backups close together. A backup made less than 6 hours ago is skipped, so rebooting several times does not use up the history.
- The work is split so that as much as possible is tested Python. `deploy/backup.sh` and `deploy/restore.sh` run as root and only unlock the stick (`cryptsetup open` with a key file), mount it `noexec,nosuid,nodev`, and unmount and lock it again from a shell `trap`, so it is locked even after an error. Everything that touches data is `repair_tracker/backup.py`.
- The copying runs as the app's own user, not as root. A root process that opened the SQLite database could leave root-owned `-wal` and `-shm` files in the data folder, which would stop the app opening its own database. The stick's backup folder is handed to the app user before each run and each restore, because on a rebuilt host the app user may have a different number and could not otherwise read the files.
- The database is copied with SQLite's backup function, which is safe while the app is running, then switched out of WAL mode so the copy is a single file, and checked with `PRAGMA integrity_check`.
- On the stick, photos and PDFs are stored once under `blobs/`, named by their hash, and are copied only if missing or the wrong size. Each backup is a folder under `generations/` holding the database copy and a `manifest.json` listing every file with its checksum. The newest 10 are kept.
- A backup is built in a temporary folder and renamed into place when complete, so a pulled stick leaves nothing that looks finished. Leftover temporary folders more than a day old are cleared.
- A damaged live file (one whose contents do not match its name) is skipped and reported, and the rest of the backup still happens.
- `repair_tracker/backup.py` writes `backup-status.json` in the data folder after every run, and the app reads it. A failed backup, a backup that skipped something, or no success for 30 days shows a warning at the top of every page. The installer writes a "no backup yet" status, so a missing backup is never silent. The exit code 3 means "stopped on a problem it understands and has reported", so the shell can tell it from a crash.
- A restore checks the whole backup, every file against its checksum and the database against `quick_check`, before touching anything. The manifest comes from a stick, so every file name in it is checked against the allowed folders, file types and hash format, so it cannot name a path outside them. The database it replaces is moved aside to `before-restore-...`, never deleted. After a restore the app shows a warning until a new backup is made.
- `restore.sh` stops the app first and starts it again afterwards, even if the restore fails. It will not run without a person to confirm or `--yes`. `--data-dir` restores into a scratch folder without touching the running app, which is how to test a restore.
- A recovery passphrase for the stick is kept away from the host, and a second stick is kept unplugged and swapped monthly. That is the protection against anything that damages the host or whatever is plugged into it.
- Photos and documents are never deleted from the stick by pruning, since later backups may still use them.

## 8. Testing

- Unit tests for money calculations, stock deduction (including the "not enough stock" case), status changes and search.
- A test that confirms component quantity equals the sum of its stock movements, and that the `check-stock` command finds books that have been edited by hand.
- A concurrency test, with two connections racing for the last part.
- A migration test that upgrades a database that already holds data.
- Login, CSRF and upload tests, including rejected file types. A test walks every route in the app to check that each needs a login and each POST needs a CSRF token.
- The tests run in GitHub Actions on every pull request, with lint, `bandit`, `pip-audit`, `shellcheck` and a secret scan.
- A backup and restore test on a scratch folder.
- Manual checks on an iPhone and an Android phone for the QR labels, and a printed test label on the P21.

## 9. Build plan

| Phase | Content | What it teaches |
|---|---|---|
| 1 | Project skeleton, database, users and login | Flask structure, password hashing, sessions |
| 2 | Items, notes, photos, status flow | Forms, file uploads, validation |
| 3 | Components, stock movements, parts used, profit | Transactions, data integrity, money handling |
| 4 | PDF library and links | File storage, content types |
| 5 | Search and CSV export | SQLite full-text search |
| 6 | QR label images | Image generation |
| 7 | Install script, systemd, firewall, backup and restore | Linux administration, hardening |
| 8 | Direct label printing over Bluetooth (optional) | Sockets, binary protocols, hardware integration |
| 9 | HTTPS with Caddy (in-app camera scanning dropped) | TLS, certificate authorities, browser security rules |
| 10 | Code 128 barcode labels, USB scanner, search box jumps to a record. Not started | Barcode encoding, keyboard-wedge input, removing a dependency |
| 11 | Sortable lists. Built | Safe query building, sort order, NULL handling |
| 12 | Stage bar and status history. Built | A state machine in the interface, data migration from a log |
| 13 | Reports page. Built | Aggregation, date handling, drawing SVG charts |

Phases 1 to 7 are built, which is a working first version on plain HTTP over the home network. Phase 8 adds optional direct label printing. Phase 9 adds HTTPS. Phases 11 and 12 are built. Phases 10 and 13 are agreed but not started (section 11).

### Code layout

| File | Job |
|---|---|
| `repair_tracker/__init__.py` | Creates the app, loads the secret key, runs migrations, sets security headers |
| `db.py` | Connections, migrations and `write_transaction` |
| `auth.py`, `csrf.py`, `users.py` | Login, lockout, CSRF tokens, creating users |
| `items.py`, `status.py`, `images.py` | Item rules, the status flow, photo checks and storage |
| `documents.py` | The PDF library, tags and document links |
| `history.py`, `stages.py` | The status history table, and what the stage bar shows, worked out from it without any web code |
| `sorting.py`, `listing.py` | Sorting a list by a clicked heading, and the columns and rows of the item, stock and document lists |
| `search.py`, `export.py` | Full-text search, and the CSV downloads |
| `labels.py`, `views_labels.py` | Drawing the label images, and the `/go/` page a QR code opens |
| `backup.py` | Backups, restores and the status file, run on its own with `python3 -m repair_tracker.backup` |
| `wsgi.py` | The entry point gunicorn uses |
| `deploy/` | The installer, backup and restore scripts, systemd units and example settings |
| `stock.py`, `money.py`, `profit.py` | Stock rules, money in pence, profit |
| `views_*.py`, `main.py` | Web pages. They read the form, call the rules and show the result |
| `cli.py` | `create-user`, `check-stock`, `check-history` and `reindex-search` commands |

The rules live in the modules without `views` in their name. This keeps them testable without a web request.

## 10. Risks and open items

| Item | Note |
|---|---|
| Label size and resolution | The 96 x 320 pixel size and 203 dpi come from a community project, not Nelko. Print one test label before a batch |
| Ubuntu version | Confirmed as 24.04.5 LTS with Python 3.12.3, the same as the CI runner. Check apt package versions against this release |
| 14 mm label height | A QR code this small needs a short address and a good print. Superseded: phase 10 replaces the QR code with a barcode |
| iPhone trust for a local CA | Needs an extra step to turn on full trust. Less important once phones are dropped, but any browser on the home network needs to trust the certificate |
| USB stick failure | A single stick can fail. Use the second stick and test restores |
| Stick passphrase | Decide where the recovery passphrase is stored. Without it, and without the key file, the backups cannot be read |
| Scripts not run on real hardware | `install.sh`, the units and the LUKS steps have been tested only with fake commands. Run the dry run first, follow `install.md`, and test a restore |
| Plain HTTP | Until phase 9 the sign-in travels unencrypted across the home network |
| Unofficial printer protocol | It was reverse engineered and may break if Nelko changes the firmware. Image download stays as the fallback |
| Single Bluetooth connection | The printer accepts one link at a time. If the phone's Nelko app is connected, the host cannot print |
| Bluetooth on the host | The controller is visible. Confirm it can pair with and print to the P21 in phase 8 |
| Python without FTS5 | A Python whose SQLite lacks FTS5 cannot run the app. Ubuntu's does not have this problem. The app says so clearly at start-up |
| Label orientation and print test | Which way to turn the label for the Nelko app is not known. Print a test label turned each way, and scan it with the barcode scanner |
| Pillow version | The tests ran on Pillow 13 on a Mac. Ubuntu's `python3-pil` is 10.2. The code uses only features present in 10.1 and later, but run the tests on the host to confirm |
| iPhone photos | Photos in HEIC format are refused. No longer a concern if photos are not uploaded from a phone, and only matters if that changes |
| PDF viewing in browsers | Check the built-in viewer on desktop Chrome, Firefox and the phones, including opening at a page |
| No deletion of photos or documents | A mistaken upload stays. Deleting needs a check that nothing else uses the file |
| Waiting for parts to scrapped | The status flow does not allow it. An item given up on while waiting cannot be scrapped. Adding the move is a small change |
| Barcode print quality (planned) | A 12 digit Code 128 barcode only fits the label at 2 dots a bar (0.25 mm), where thermal print blur can matter. A test label with several sizes, scanned with the real scanner, is the first step of phase 10 |
| Scanner behaviour not yet seen (planned) | The scanner is untested. It must be in keyboard mode and send Enter. Check its settings, and the iMac's port type |
| Scan lands in the wrong field (planned) | A keyboard-mode scanner types into whichever field has focus. A scan while a note is being typed would put the code in the note. A Scan page with an always-focused field is the answer if this happens |
| Status history backfill (planned) | History for existing items would be rebuilt by reading the activity log's text. Check the result against a few real items before relying on it |
| Report definitions open (planned) | Fees timing, scrapped items and parts as money out are undecided. See `scope.md`, "Open decisions" |

## 11. Planned changes (agreed, not started)

These were agreed after the first version was deployed. Nothing here is built. They are written down so that the work can be picked up later, or after other work, without having to recover the reasoning.

### 11.1 Order and dependencies

| Phase | Depends on | Notes |
|---|---|---|
| 10 Barcode labels and scanner | The scanner arriving, for the test label | Do first. Removes the `segno` dependency and the base URL setting |
| 11 Sortable lists | Nothing | Built first, as it was independent of phase 10 |
| 12 Stage bar and status history | Nothing, but best after 11 | Built. The status history table is shared with phase 13 |
| 13 Reports page | Phase 12 for repaired dates and time to repair | Money and parts reports do not need phase 12 and could be built first |

Phase 8 (direct Bluetooth printing) is unchanged, and sends whichever label image phase 10 produces. Phase 9 (HTTPS) is unchanged, except that in-app camera scanning is no longer part of it. HTTPS is still worth doing, because the sign-in travels in plain text across the home network.

### 11.2 Phase 10: barcode labels, USB scanner and search

**Why.** A QR code holding a web address does not fit a 14 x 40 mm label well. A barcode of just the code is much smaller, and a USB scanner behaves like a keyboard, so the app needs almost no scanner-specific code.

**The scanner.** It is bought and on its way. It must support keyboard (HID) mode and Code 128, and send Enter after each scan, which is the default on nearly all of them. It is plugged into the workshop iMac. Current iMacs have USB-C ports only, so an adapter or a wireless model may be needed. The scanner types characters as if from a US keyboard. Digits and the hyphen come out right on any keyboard layout. Other symbols can come out wrong, which is why only digits and the `C-` code are encoded, and part numbers are not.

**What goes on the label.**

| | Item label | Component label |
|---|---|---|
| Large text | The 12 digit Item ID | The part number |
| Barcode of | The Item ID | The `C-` code, such as `C-0001` |
| Dropped | The `R-` code and make and model line, for lack of room | The code and location line |

- The label is 320 dots wide and 96 high (40 x 12 mm), pure black and white, as now. It can still be downloaded flat or turned either way.
- An Item ID on its own in large type is 312 dots wide, which gives digits about 4.3 mm tall, against 2.8 mm today. The text uses nearly the whole length, leaving about 4 dots (0.5 mm) at each end, and a test print should check that the printer does not clip it.
- Beneath the text goes the barcode, about 45 dots (5.5 mm) tall. The exact heights are set with the test print.

**Barcode size.** Code 128 in subset C packs digits two to a symbol. A 12 digit code is 101 modules: the start symbol (11), six data symbols (66), the check symbol (11) and the stop symbol (13). Scanners need blank space on each side, normally 10 modules, so about 121 modules. At 2 dots a module (0.25 mm) that is 242 dots, about 30 mm, and fits. At 3 dots it would be 363 dots and does not fit. So 2 dots is the practical size. A `C-0001` code in subset B is also 101 modules. Most scanners list a minimum bar width well below 0.25 mm, but the scanner's specification should be checked. A QR code holding only the code would still be 3 dots a square, so it is no easier to scan and the barcode is preferred.

**First step: a test label.** Before anything else changes, produce a label sheet with the same code at several sizes (for example 2 dots, and larger where it fits with a shorter code), print it on the P21, and scan each. This finds the smallest size the scanner reads reliably, and also shows which way up the label prints.

**Encoding.** The Code 128 encoder is written in the project, about 60 lines, so no new dependency is added. It is tested against known encodings, and the generated labels are read back with a real decoder (macOS's Vision framework can read Code 128), as was done for the QR codes. A test also checks the bars dot by dot against the encoding.

**Search box jump.** The box in the header already submits on Enter, which is what the scanner sends. New rule, checked before searching:

| What was typed (trimmed, case ignored) | Result |
|---|---|
| Exactly 12 digits | Open the item with that Item ID |
| `R-` and digits | Open that item |
| `C-` and digits | Open that component |
| A code that matches nothing | The search results page, with a message that no item or component has that code |
| Anything else | A normal search |

The home and search pages can put the cursor in the search box on load. The `accesskey` attribute can give a keyboard shortcut to jump to it without any JavaScript.

**Removed.** The QR drawing, the `segno` package (from `requirements.txt`, the apt list in `install.sh` and `install.md`), the `REPAIR_TRACKER_BASE_URL` setting and its check and the label panel's address text, the phone scanning text and the phone-specific test notes. **Kept.** The `/go/` address, the label download, the turned versions, the label size settings and the black-and-white conversion.

**Tests.** Encoder against known vectors, and every bar checked; a size that does not fit is refused with a message; the search jump for each row of the table, including codes that do not exist and odd input; the label routes need a login; the removed setting no longer stops the app starting if it is still set.

### 11.3 Phase 11: sortable lists (built)

**Items list.** Clickable column headings. One click sorts ascending, another descending, with an arrow showing the direction. The sort is in the page address as `sort` and `dir`, so the back button and bookmarks work, and no JavaScript is needed.

| Column (`sort=`) | Sorts by | Notes |
|---|---|---|
| Code (`code`) | Row number | The default, descending, so the newest item is first, as the list has always been |
| Item ID (`item_id`) | Item ID | Date acquired, then sequence |
| Make (`make`) | Make, then model | Now its own column. An item with no make sorts last |
| Model (`model`) | Model | Text order, so `2270` sorts before `500` |
| Serial number (`serial`) | Serial number | Blank sorts last |
| Status (`status`) | Position in the workflow | Acquired, Diagnosing, Waiting for parts, Repaired, Listed, Sold, Scrapped. Not alphabetical |
| Acquired (`acquired`) | Date acquired | |
| Sold (`sold`) | Date sold | New column. Items not sold sort last in either direction |
| Price (`price`) | Purchase price | New column |
| Profit (`profit`) | Profit | New column. Worked out by the same function as the item page. Blank for items that are not sold, which sort last |

- The sort key and direction come from a fixed list in the code (`listing.py`). They are only looked up in that list and are never placed in a query. An unknown key or direction gets a 400 error, as an unknown status filter does.
- **Sorting is done in Python, not SQL** (`sorting.py`). Profit is worked out by one function, and copying it into SQL would give two calculations that could drift apart. SQLite's NOCASE cannot ignore accents. And the lists are small. The rows are read in Item ID order, then sorted, and Python's sort keeps equal rows in their incoming order even when reversed, so ties are in Item ID order in both directions.
- Text sorts ignore capitals, accents and surrounding spaces. By character code an accented e sorts after z, so without this "Eclair" would come after "Zebra". A name with and without an accent counts as a tie.
- A value of nothing (empty text, no date, no profit) goes last in both directions, so sorting by date sold always starts with sold items. Zero is a real value and is not treated as missing.
- The status filter works with the sort. A heading link keeps the filter, and a filter link keeps the sort, but only if a sort was chosen, so the plain list has plain links.
- Headings carry `aria-sort`, and the arrow is text, not only colour.
- The default order is deliberately the old one (newest first). The first design note said Item ID ascending. Item IDs can be typed in from an old spreadsheet and need not follow the order items were added, so row number was used to keep today's order exactly.

**Stock list.** Sortable by Code, Part number, Location, In stock and Average cost, default Part number ascending as before. Description, package and reorder level are plain headings. A part with no location sorts last. A part with no stock has an average cost of 0, so it sorts last by cost, descending. The low-stock filter and the sort keep each other's settings. Ties are in row number order.

**Document list.** Sortable by Title, Size and Added, default Title ascending as before. Added is a new column, in UK time. Dates only have one second of detail, so documents added in the same second are tied and stay in row number order. The tag filter and the sort keep each other's settings, including the "Show all" link.

**Not built, still proposed.** A filter by make and by date range, and paging at 50 items a time, with the sort applied before paging.

**Tests.** Each column in both directions on mixed data; ties stay in a fixed order in both directions; blanks, zero and empty dates sort as described; accents and capitals; an unknown key, an unknown direction and an attempt to place SQL in the key are refused with the data untouched; the sort works with the status, low-stock and tag filters, and each keeps the other; the profit column equals the item page; every list needs a login; markup in a value is shown as text. Fifteen deliberate faults were put into the code to check these tests notice them. One got through, a loose pattern in a test about the filter links, and the test was tightened.

### 11.4 Phase 12: stage bar and status history (built)

**The bar.** Across the top of the item page, like a Dynamics business process flow. **It is display only.** It has no buttons, links or forms. The first version made the stages clickable, which was a misunderstanding, and was changed.

- Five stages, drawn as arrows pointing right to show the direction of the flow: Acquired, Diagnosing, Repaired, Listed, Sold. Finished stages are ticked and the current stage is highlighted. Each stage shows the date it was first entered, and the current one shows days there ("here for 3 days", or "today").
- **The arrow shape** is done with CSS `clip-path`. Each stage is an arrow-shaped block in its outline colour, with a slightly smaller copy of the same shape on top in the fill colour, which leaves an outline. Stages overlap so that each point fits into the notch of the next, with a small gap. The first stage has a flat left edge. This needs no images and no JavaScript.
- **Waiting for parts is a hold on Diagnosing, not a stage.** The flow is Diagnosing to Waiting for parts and back to Diagnosing, never straight on from Waiting. While an item is waiting, the Diagnosing stage turns amber and says "Waiting for parts" with how long. This was chosen over a dimmed sixth stage, which would misdescribe the loop.
- **Changing status uses the drop-down** directly below the bar, which is the same form as before the bar existed. It shows the current status, marked "(current)", and offers only the moves the flow allows. So from Diagnosing it offers Waiting for parts, Repaired and Scrapped, and from Waiting for parts only Diagnosing. When Sold is a choice, it also takes the sale price and date. When Scrapped is a choice, a note under it says that Scrapped is final, since there is no way back and no confirmation step. Once an item is sold or scrapped there is no drop-down.
- A scrapped item shows the bar greyed out, keeping the ticks of the stages it reached, with a red Scrapped marker and date at the end. A sold item shows every stage ticked.
- The drop-down is a form with the CSRF token and the status the person was looking at, so a stale page is refused, as before. The rules stay in `items.change_status`, and a forged request for a move the flow forbids is refused there whatever the page shows.
- Stage state is not conveyed by colour alone. Finished stages have a tick and hidden text "completed", the current stage has `aria-current="step"` and hidden text, and the section has an `aria-label`.
- **Where the logic lives.** `stages.build` takes the item's status, its history, today's date and the time zone, and returns plain data: each stage's state, date and days. It says nothing about what can be clicked, and a test checks that. The template only draws it.
- Dates are shown in UK time. Days are calendar days, so something moved at 23:59 is one day old at 00:01. A stage entered twice (Diagnosing, hold, Diagnosing again) counts from the first time. The hold counts from the latest time it began.

**Status history table.** `status_changes`: item, from status (empty for the first row), to status, user (empty for a row worked out after the fact) and time. A row is written in the same transaction as every status change and when an item is created. The database refuses an unknown status or a move to the same status. It gives:

- the date each stage was entered, and days in the current stage, shown on the bar;
- the repaired date and time to repair for the reports page.

**Existing items (migration 0008).** Every item gets a starting row from its creation time. Then the moves are read back out of the activity log, whose `status_changed` rows hold text such as `R-0007: diagnosing -> repaired` with a time and user. This is done in SQL, taking the text apart with `substr` and `instr`, since migrations here are SQL files. A line that does not fit the pattern, names an item that does not exist, holds an unknown status or is not a move is skipped, so that one odd line cannot stop the upgrade. Finally, if an item's history does not end at the status it is in (because log lines were missing), one row is added to get it there, with no user, dated from when the item was last changed. That row may jump over stages, which the flow would not allow, so the check below reports it. A test links the text the code writes to the text the migration reads, so they cannot drift apart.

**`check-history`.** `flask --app repair_tracker check-history` (or `repair-tracker-admin check-history` on the host) reports every item whose history has no rows, does not start with the item being acquired, has a gap, makes a move the flow does not allow, or ends somewhere other than the item's current status. Run it once after upgrading, and look at anything it names against the repair log.

**Tests.** `test_stages.py` covers the bar for every status, scrapped, hold, dates in UK time across the summer clock change, and days. `test_stage_pages.py` checks that the bar has nothing to click, and changes status through the real drop-down. Its helper refuses to choose a status the page did not offer, so every use of it also checks the choices. `test_history.py` covers the history rows, the consistency check, and the upgrade on a messy old database. Deliberate faults were put into the code to check the tests notice them: a button or form put back in the bar, the drop-down removed, scrapped missing from it, the warning removed, a wrong flow rule, and a narrow page, among others. All were caught.

**Not built.** A history list on the item page showing every move and who made it. The data is there, and the repair log already shows each change in words.

### 11.5 Phase 13: reports page (built)

**Page.** The Reports page is the home page at `/` (`views_reports.py`, `reports.py`, `charts.py`). Signing in opens the Items list. The top navigation reads Items, Stock, Documents, Reports,, with no brand link before them. The old home page's content (counts by status, totals, the low-stock count) is the first panel. It is signed in only, with a year picker. Charts are inline SVG drawn by the server in Python. There is no charting library and no JavaScript. The app's security policy blocks inline style attributes, so the charts use SVG attributes and CSS classes only. Each report can be downloaded as CSV, with text passed through the same formula protection as the other exports.

**Reports.**

| Report | Content | Source |
|---|---|---|
| Money by month | Money in (sales, by month sold), money out (purchases by month acquired, fees, parts) and profit | Items, parts used, stock movements |
| Profit by month sold | Each sold item's profit in the month it was sold, so costs sit with the sale they belong to | Items, parts used |
| Parts used | Each part ranked by times used, quantity and cost, and parts never used | Parts used, components |
| Repairs per month | Items acquired, items sold, and with phase 12 items repaired, with average time to repair and to sell | Items, status history |

**Dates.** `acquired_on` and `sold_on` are dates and are used as they are. Times such as when a part was used are stored in UTC and are converted to UK time before the month is taken, so that something done just after midnight lands in the right month. Months with nothing in them are shown as zero.

**Definitions (decided).** Fees count in the month sold. A scrapped item is a loss in the month it was scrapped (purchase price plus parts used, no fees), and `profit.totals` includes it everywhere, so the Reports page shows a separate scrapped loss line. A single item's profit is unchanged. Parts are shown as bought (stock received, not opening stock) and as used. The year comes from `?year=`, defaults to this year in UK time, and a bad value gives a 400. Downloads are at `/reports/<name>.csv?year=`.

**Tests.** The monthly totals equal the sum of the item pages' profit and the CSV export on the same data; items either side of a month boundary and a UTC-to-UK boundary land in the right month; an empty year shows zeros; scrapped items follow the decision; every chart and download needs a login.

### 11.6 The item page layout (built)

- The page is, from the top: the heading and links, the stage bar, the status drop-down, and then a two-part layout (`.item-layout`).
- **Left:** one panel (`.item-details`) for the Item and Money details. It stretches to the full height of the page, so it reads as a column. It is 24rem wide.
- **Right** (`.item-panels`): a two-column block (`.panel-columns`) of the four small panels, then two full-width panels. The columns are two stacked columns, each a flex column: Repair seal over Photos on the left, and Documents over Label on the right. Parts used and the Repair log (`.panel.wide`) follow, full width, since both are tables or long lists.
- **Why two explicit columns.** The first attempt let the browser balance the four panels with CSS `columns`. It put three in one column and one in the other, and a negative margin used to remove the extra gap made the next panel touch them. Two fixed columns were simpler and look right. The split is by the usual height of each panel, and a long photo list simply makes the left column taller.
- **Links that open a file open in a new tab.** These are photo thumbnails, document links in the Documents panel (on item and component pages), the repair log's "Open ... at page" link, and "Open PDF" on a document's page. They use `target="_blank"` with `rel="noopener"`, so the new page cannot reach back into this one. Each also carries hidden text, "(opens in a new tab)", so a screen reader says so, using the same `sr-only` style as the stage bar. Downloads (the label images and "Download" on a document) and links between app pages stay in the same tab. `test_new_tab_links.py` walks every link on every page to check this, including that no ordinary link opens a new tab and that every new-tab link is safe.
- On a window narrower than 75rem the left panel stacks above the right, and below 55rem the two columns become one. This is not designed for phones, but a narrow window should not squeeze.
- `test_item_layout.py` checks that every part of the page is still there exactly once and in the right place, and checks that every tag is closed. The tag check was added because the first version of this layout had a stray closing `div`, which a browser quietly puts up with and the other tests did not notice.

### 11.7 Phone use dropped

The app is used from the workshop iMac. Phone scanning goes with phase 10. Photos are not uploaded from a phone, so the HEIC risk no longer matters. New pages are designed for a desktop screen and are not tested on narrow screens. The page content was widened from 40rem to 88rem for this, which suits the ten-column items list and the stage bar. The rest of the layout is not reworked.
