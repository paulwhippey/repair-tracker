# Repair Tracker: Design

Version 0.1. Status: draft. See `scope.md` for what is in and out of scope.

## 1. Context

![System context](images/context.png)

Two users reach the app from phones and a laptop on the home network. The app, its database and uploads sit on one Ubuntu host. A timer runs a backup after each boot to an encrypted USB stick. Labels can be printed from the host over Bluetooth, or saved as an image and printed from the phone using Nelko's own app.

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
- The status is changed from a drop-down that shows the current status and offers only the moves the flow allows. The sale price and date fields appear when Sold is one of the choices.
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
| 9 | HTTPS with Caddy and in-app scanning | TLS, certificate authorities, browser security rules |

Phases 1 to 7 are built, which is a working first version on plain HTTP over the home network. Phase 8 adds optional direct label printing. Phase 9 adds the camera scanner.

### Code layout

| File | Job |
|---|---|
| `repair_tracker/__init__.py` | Creates the app, loads the secret key, runs migrations, sets security headers |
| `db.py` | Connections, migrations and `write_transaction` |
| `auth.py`, `csrf.py`, `users.py` | Login, lockout, CSRF tokens, creating users |
| `items.py`, `status.py`, `images.py` | Item rules, the status flow, photo checks and storage |
| `documents.py` | The PDF library, tags and document links |
| `search.py`, `export.py` | Full-text search, and the CSV downloads |
| `labels.py`, `views_labels.py` | Drawing the label images, and the `/go/` page a QR code opens |
| `backup.py` | Backups, restores and the status file, run on its own with `python3 -m repair_tracker.backup` |
| `wsgi.py` | The entry point gunicorn uses |
| `deploy/` | The installer, backup and restore scripts, systemd units and example settings |
| `stock.py`, `money.py`, `profit.py` | Stock rules, money in pence, profit |
| `views_*.py`, `main.py` | Web pages. They read the form, call the rules and show the result |
| `cli.py` | `create-user`, `check-stock` and `reindex-search` commands |

The rules live in the modules without `views` in their name. This keeps them testable without a web request.

## 10. Risks and open items

| Item | Note |
|---|---|
| Label size and resolution | The 96 x 320 pixel size and 203 dpi come from a community project, not Nelko. Print one test label before a batch |
| Ubuntu version | Confirmed as 24.04.5 LTS with Python 3.12.3, the same as the CI runner. Check apt package versions against this release |
| 14 mm label height | A QR code this small needs a short address and a good print. Test scanning from both phones |
| iPhone trust for a local CA | Needs an extra step to turn on full trust. Document it in the README |
| USB stick failure | A single stick can fail. Use the second stick and test restores |
| Stick passphrase | Decide where the recovery passphrase is stored. Without it, and without the key file, the backups cannot be read |
| Scripts not run on real hardware | `install.sh`, the units and the LUKS steps have been tested only with fake commands. Run the dry run first, follow `install.md`, and test a restore |
| Plain HTTP | Until phase 9 the sign-in travels unencrypted across the home network |
| Unofficial printer protocol | It was reverse engineered and may break if Nelko changes the firmware. Image download stays as the fallback |
| Single Bluetooth connection | The printer accepts one link at a time. If the phone's Nelko app is connected, the host cannot print |
| Bluetooth on the host | The controller is visible. Confirm it can pair with and print to the P21 in phase 8 |
| Python without FTS5 | A Python whose SQLite lacks FTS5 cannot run the app. Ubuntu's does not have this problem. The app says so clearly at start-up |
| Label orientation and print test | Which way to turn the label for the Nelko app is not known. Print a test label turned each way, and scan it with both phones |
| Pillow version | The tests ran on Pillow 13 on a Mac. Ubuntu's `python3-pil` is 10.2. The code uses only features present in 10.1 and later, but run the tests on the host to confirm |
| iPhone photos | Photos in HEIC format are refused. Safari usually converts to JPEG when uploading through a form, but this has not been tested |
| PDF viewing in browsers | Check the built-in viewer on desktop Chrome, Firefox and the phones, including opening at a page |
| No deletion of photos or documents | A mistaken upload stays. Deleting needs a check that nothing else uses the file |
| Waiting for parts to scrapped | The status flow does not allow it. An item given up on while waiting cannot be scrapped. Adding the move is a small change |
