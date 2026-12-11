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
| Labels | Python QR library and Pillow | Makes 96 x 320 pixel images for 14 x 40 mm labels |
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

- Each item and component has a short code, such as `R-0042` or `C-0107`. The QR code holds the full address, for example `https://repairs.home/c/C-0107`.
- Phase 1: the phone's normal camera reads the QR code and opens the page.
- Phase 2: with HTTPS, an in-app scan button uses the phone camera. Android Chrome has built-in barcode detection. Safari on iPhone does not, so the app falls back to a JavaScript scanner library.
- Label image: 96 x 320 pixels for a 14 x 40 mm label. The P21 prints at 203 dpi and its print head is only 96 dots (12 mm) wide, so the QR code is at most about 12 mm square, with the short code as small text beside it. Label size is a setting.

### Direct label printing

The P21 accepts a short sequence of text commands over Bluetooth Classic (RFCOMM channel 1): `SIZE`, `GAP`, `DENSITY`, `CLS`, `BITMAP` and `PRINT`. The image is sent as raw 1-bit data, 12 bytes per row for 320 rows, where a 0 bit prints black. The protocol is documented by the community project merlinschumacher/nelko-p21-print. It is not official.

- A small module of our own, roughly 50 lines, implements this. The app does not depend on the project's script.
- A Print label button on an item or component sends the image to the printer. If the printer is not reachable, the user is offered the image download instead.
- The printer allows one Bluetooth connection at a time, so the app opens it only for the length of a print and closes it.
- The printer is paired with the host once, using the host's Bluetooth tools. The app runs as its own unprivileged user. Pairing needs an administrator, and printing is expected to work without root, as described by the project. Test this on the host.
- Printing is an optional phase. The rest of the app works without it.

### Search

SQLite full-text search (FTS5) across item make, model, fault, notes and component part numbers. Documents are searched by title and tags.

## 5. Security design

| Threat | Control |
|---|---|
| Visitor on wifi reaches the host | Guest wifi on the router. Host firewall allows the app port only from the home network |
| Password guessing | Salted scrypt hashes, an account locks for 15 minutes after 5 failed logins, an unknown username gets the same message and timing as a wrong password, 8-hour session |
| Forged requests | CSRF token on every POST, checked for all routes by one test, and a session cookie marked HttpOnly and SameSite=Lax |
| A page left without a login check | The items, stock and documents pages check for a login in one place, and a test visits every route to confirm it |
| Malicious upload | Allow only JPEG, PNG, WebP and PDF, check the file header, size limits, store outside the web root under a hash name, serve only to signed-in users with a safe content type and `nosniff` |
| SQL injection | Parameterised queries only |
| Script injection | Jinja auto-escaping, a strict content security policy |
| App compromise | Own unprivileged user, no shell, systemd sandboxing (`NoNewPrivileges`, `ProtectSystem=strict`, limited write paths) |
| SSH attack | Key-only SSH, root login off, allowed only from the user's computer |
| Eavesdropping on the network | HTTPS in phase 9. Until then the app is on the home network only |
| Supply chain | Few dependencies, apt packages where available, hash-pinned PyPI packages, no npm, manual updates |
| Unpatched system | `unattended-upgrades` for Ubuntu security fixes |
| Bluetooth printer | The P21 pairs without a PIN, so only a person in physical range could connect to it. The host's Bluetooth is not left discoverable, and the app only sends label print commands |
| Ransomware or disk failure | Offline encrypted backups with generations, second stick rotated, tested restore |

Residual risk: someone with root access to the host can read everything while it is running. The offline backups are the protection for that case.

## 6. Deployment

- Hardware: Intel NUC5i3RYK with 8 GB RAM and a 111.8 GB SSD. Ubuntu 24.04.5 LTS, Python 3.12.3. Built-in Bluetooth is visible to `bluetoothctl`. The CMOS battery has been replaced.
- Folder on the host: `/opt/repair-tracker` for code, `/var/lib/repair-tracker` for the database and uploads.
- `install.sh` creates the app user, a Python virtual environment, the database, the systemd units, the firewall rules and the backup timer. It asks before changing anything outside the app's folders.
- `repair-tracker.service` starts the app after the network is up and restarts it on failure.
- Updating means copying the new version over and restarting the service. The database migrates itself from numbered SQL files.
- The host is powered on and off often. SQLite WAL mode and a clean service shutdown protect the data. A UPS is the only complete protection against sudden power loss.

## 7. Backup and restore

![Backup flow](images/backup-sequence.png)

- A systemd timer runs the backup a few minutes after boot, with `Persistent=true` so a missed run is not lost.
- The stick is found by its filesystem label and unlocked with a root-only key file. It is mounted only for the length of the backup.
- The database copy uses SQLite's backup command, not a plain file copy, so the copy is consistent while the app is running.
- Photos and PDFs are copied with checksums. Each backup is a dated generation, and the last 10 are kept.
- When the stick is missing or a backup fails, a flag file makes the app show a warning banner on every page.
- `restore.sh` rebuilds the database and files from a chosen generation onto a fresh host.
- A recovery passphrase for the stick is stored away from the host. A second stick is kept unplugged and swapped monthly, which is the real protection against an attacker who gets root while the first is mounted.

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

Phases 1 to 4 are built. Phases 1 to 7 give a working first version on plain HTTP over the home network. Phase 8 adds optional direct label printing. Phase 9 adds the camera scanner.

### Code layout

| File | Job |
|---|---|
| `repair_tracker/__init__.py` | Creates the app, loads the secret key, runs migrations, sets security headers |
| `db.py` | Connections, migrations and `write_transaction` |
| `auth.py`, `csrf.py`, `users.py` | Login, lockout, CSRF tokens, creating users |
| `items.py`, `status.py`, `images.py` | Item rules, the status flow, photo checks and storage |
| `documents.py` | The PDF library, tags and document links |
| `stock.py`, `money.py`, `profit.py` | Stock rules, money in pence, profit |
| `views_*.py`, `main.py` | Web pages. They read the form, call the rules and show the result |
| `cli.py` | `create-user` and `check-stock` commands |

The rules live in the modules without `views` in their name. This keeps them testable without a web request.

## 10. Risks and open items

| Item | Note |
|---|---|
| Label size and resolution | The 96 x 320 pixel size and 203 dpi come from a community project, not Nelko. Print one test label before a batch |
| Ubuntu version | Confirmed as 24.04.5 LTS with Python 3.12.3, the same as the CI runner. Check apt package versions against this release |
| 14 mm label height | A QR code this small needs a short address and a good print. Test scanning from both phones |
| iPhone trust for a local CA | Needs an extra step to turn on full trust. Document it in the README |
| USB stick failure | A single stick can fail. Use the second stick and test restores |
| Stick passphrase | Decide where the recovery passphrase is stored |
| Unofficial printer protocol | It was reverse engineered and may break if Nelko changes the firmware. Image download stays as the fallback |
| Single Bluetooth connection | The printer accepts one link at a time. If the phone's Nelko app is connected, the host cannot print |
| Bluetooth on the host | The controller is visible. Confirm it can pair with and print to the P21 in phase 8 |
| iPhone photos | Photos in HEIC format are refused. Safari usually converts to JPEG when uploading through a form, but this has not been tested |
| PDF viewing in browsers | Check the built-in viewer on desktop Chrome, Firefox and the phones, including opening at a page |
| No deletion of photos or documents | A mistaken upload stays. Deleting needs a check that nothing else uses the file |
| Waiting for parts to scrapped | The status flow does not allow it. An item given up on while waiting cannot be scrapped. Adding the move is a small change |
