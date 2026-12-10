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
- Documents are stored once and identified by checksum. `doc_links` connects a document to an item or a component, with an optional page number.

### Item status flow

![Item status](images/item-status.png)

## 4. Key flows

### Using a part on a repair

![Use a part](images/use-part-sequence.png)

All the steps run in one database transaction. If the stock is too low, nothing changes and the user sees an error. This is the main place where the design protects data consistency, and it is a good place to write the first tests.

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

Repo describing this is here: [merlinschumacher GitHub repo](https://github.com/merlinschumacher/nelko-p21-print)

### Search

SQLite full-text search (FTS5) across item make, model, fault, notes and component part numbers. Documents are searched by title and tags.

## 5. Security design

| Threat | Control |
|---|---|
| Visitor on wifi reaches the host | Guest wifi on the router. Host firewall allows the app port only from the home network |
| Password guessing | Hashed passwords (scrypt or Argon2), login rate limiting, session timeout |
| Forged requests | CSRF token on every form |
| Malicious upload | Allow only PDF and common image types, check the file header, size limit, store outside the web root, serve with a safe content type |
| SQL injection | Parameterised queries only |
| Script injection | Jinja auto-escaping, a strict content security policy |
| App compromise | Own unprivileged user, no shell, systemd sandboxing (`NoNewPrivileges`, `ProtectSystem=strict`, limited write paths) |
| SSH attack | Key-only SSH, root login off, allowed only from the user's computer |
| Eavesdropping on the network | HTTPS in phase 2. Until then the app is on the home network only |
| Supply chain | Few dependencies, apt packages where available, hash-pinned PyPI packages, no npm, manual updates |
| Unpatched system | `unattended-upgrades` for Ubuntu security fixes |
| Bluetooth printer | The P21 pairs without a PIN, so only a person in physical range could connect to it. The host's Bluetooth is not left discoverable, and the app only sends label print commands |
| Ransomware or disk failure | Offline encrypted backups with generations, second stick rotated, tested restore |

Residual risk: someone with root access to the host can read everything while it is running. The offline backups are the protection for that case.

## 6. Deployment

- Hardware: Beelink SER3 mini PC with built-in Bluetooth, to be verified on the host.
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
- A test that confirms component quantity equals the sum of its stock movements.
- Login, CSRF and upload tests, including rejected file types.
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

Phases 1 to 7 give a working first version on plain HTTP over the home network. Phase 8 adds optional direct label printing. Phase 9 adds the camera scanner.

## 10. Risks and open items

| Item | Note |
|---|---|
| Label size and resolution | The 96 x 320 pixel size and 203 dpi come from a community project, not Nelko. Print one test label before a batch |
| Ubuntu version | Check on the host before choosing apt package versions |
| 14 mm label height | A QR code this small needs a short address and a good print. Test scanning from both phones |
| iPhone trust for a local CA | Needs an extra step to turn on full trust. Document it in the README |
| USB stick failure | A single stick can fail. Use the second stick and test restores |
| Stick passphrase | Decide where the recovery passphrase is stored |
| Unofficial printer protocol | It was reverse engineered and may break if Nelko changes the firmware. Image download stays as the fallback |
| Single Bluetooth connection | The printer accepts one link at a time. If the phone's Nelko app is connected, the host cannot print |
| Bluetooth on the host | Check the SER3's adapter works under Ubuntu before building phase 8 |
