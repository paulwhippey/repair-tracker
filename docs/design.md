# Repair Tracker: Design

How the app is built. See `scope.md` for what it does and what to do after installing, and `install.md` for putting it on the host.

The diagrams are Mermaid files in `docs/images/` with the pictures made from them. To remake one: `mmdc -i docs/images/NAME.mmd -o docs/images/NAME.png -s 2 -b white`.

## 1. Context

![System context](images/context.png)

Two users reach the app from the workshop iMac (which has a USB barcode scanner) and a laptop on the home network. The app, its database and uploads sit on one Ubuntu host. A timer runs a backup after each boot to a folder on the host's disk. Labels are saved as an image and printed with Nelko's own app.

## 2. Architecture

A single Flask application serves HTML pages. There is no separate API, no JavaScript and no build step. Pages are rendered on the server with Jinja templates, and forms are normal HTML forms.

| Part | Technology | Job |
|---|---|---|
| Web app | Flask, Jinja templates | Pages, forms, login, search, reports |
| Data | SQLite in WAL mode | Items, stock, users, activity |
| Files | Folder outside the web root | Photos and PDFs, named by checksum |
| Web server | Gunicorn behind systemd | Runs the app, restarts on failure |
| HTTPS | Caddy, from Ubuntu's own packages, with its own certificate authority | Terminates TLS in front of the app and forwards to it on this host's own address. See HTTPS below |
| Backup | Shell script and systemd timer | Backup after each boot to a local folder |
| Labels | Pillow for the drawing, and a Code 128 encoder written for the project (`barcode.py`) | Makes the label images. Pillow is on Ubuntu 24.04 as `python3-pil`. The encoder is about 60 lines, so there is no barcode dependency |
| Charts | Server-drawn SVG (`charts.py`) | The Reports page |
| Printer link | Python's own Bluetooth serial socket (`printer.py`) | Sends labels to the Nelko P21 from the host. Nothing is installed for it beyond Ubuntu's `bluez`, used once to pair the printer |

The rules live in modules without `views` in their name, so they can be tested without a web request. The `views_*.py` files read a form, call the rules and show the result.

## 3. Data model

![Data model](images/er.png)

- Money is stored as whole pence in integers, never floating point, so profit sums are exact.
- Profit for an item is sale price, minus purchase price, minus fees, minus the sum of quantity times unit cost on its parts used. It is calculated when displayed and not stored, so it can't drift out of step.
- `parts_used` stores the unit cost at the time of use. Changing a component's average cost later does not alter the profit on past repairs.
- Component quantity is kept as a column for speed, and every change also writes a `stock_movements` row. The movements are the history, and the column should always equal their sum. The `check-stock` command compares the two.
- `activity` records who did what and when.
- Stock can never go below zero. The database refuses it as well as the code.
- Unit costs are held to whole pence. A part that costs under a penny is held as 0p or 1p, which is a known limit.
- Each item has an Item ID, held in `item_ref`, in the form YYYYMMDDSSSS: the date acquired, then a 4 digit number that counts up through that day and starts again at 0001 the next day. It is the number marked on the physical item. When it is left blank the app takes the next free number for the date, inside the write lock, so two people adding items at once cannot get the same one. A number from an old spreadsheet can be typed in. It must be 12 digits with a real date at the front, and it must be unique, which the database enforces with a unique index and two triggers (SQLite cannot add NOT NULL to an existing column). The column is called `item_ref` because other tables use `item_id` for the link to an item's row number. The `R-0001` code is the app's own short code. The `name` column is set to the make and model, or to the Item ID if both are empty, so existing links and logs keep working.
- Each item has a serial number and a free text `seal_details` field describing the repair seal. Both can be edited at any time, including after the sale. The activity log records which fields an edit changed and who made it, though not the old text.
- `items.no_serial` (migration 0011, 0 or 1, enforced by a CHECK) records that an item has no serial number. The form has a checkbox for it, and the serial input is not marked `required` in the browser, because the tick can stand in for it. The server accepts a serial number or the tick, and a tick clears any serial typed. The CSV export is unchanged.
- The item form requires a make, model and a serial number or the no-serial tick, and the component form requires a part number, description, package and location. The server checks this, and the fields are also marked `required` for the browser. Records made before this rule can have blanks, and the lists and reports handle them.
- The Add and Edit forms for items and components (`form.two-col`) are laid out in two columns, 52rem wide at most, and drop to one column below 45rem. Wide items (the no-serial tick and its note, and the Save button) span both columns. The hidden disabled button that stops Enter saving the form stays first in the form.
- The status is changed from a drop-down that shows the current status and offers only the moves the flow allows. The sale price and date fields appear when Sold is one of the choices.
- Parts can only be added to or removed from an item until it is sold or scrapped, so the profit recorded for a finished item cannot change afterwards. A part added by mistake is removed, which returns it to stock and writes a "returned" movement at the cost it was used at. The component's average cost does not change.
- The repair log (`notes`) is never edited or deleted. Entries have a kind: a person's note, an automatic status entry, an automatic parts entry, or a document entry that links to a library document and page.
- The database enforces the main rules itself with CHECK constraints: a sold item must have a sale price and date, statuses and reasons must be from the allowed lists, and money and quantities cannot be negative.
- Schema changes are numbered SQL files in `repair_tracker/migrations/` (0001 to 0012). Each records its own version as its last statement, so a change and the record of it succeed or fail together. SQLite cannot change a CHECK rule on an existing table, so a migration that needs to rebuilds the table and copies the rows over.
- Documents are stored once and identified by checksum, so the same PDF uploaded twice is one library entry. `document_links` connects a document to an item or a component, with an optional page number and a short note. A link points at one or the other, never both, and the same document, target and page cannot be linked twice.

### Item status flow

![Item status](images/item-status.png)

Waiting for parts goes to Diagnosing or to Scrapped. Scrapped can be reached from Diagnosing or Waiting for parts. Sold and Scrapped are final.

### Status history

`status_changes` holds the item, the status it came from (empty for the first row), the status it went to, the user (empty for a row worked out after the fact) and the time. A row is written in the same transaction as every status change and when an item is created. The database refuses an unknown status or a move to the same status. It gives the date each stage was entered, the days in the current stage, and the repaired date for the reports. The item page also lists every row in a Status history panel, oldest first, between Parts used and the Repair log. A row with no user shows a dash.

Migration 0008 built this for items that already existed. It gave every item a starting row from its creation time, then read the moves back out of the activity log's text (such as `R-0007: diagnosing -> repaired`) in SQL. A line that did not fit, named a missing item, held an unknown status or was not a move was skipped, so one odd line could not stop the upgrade. If an item's history still did not end at its current status, one row was added to get it there.

`flask --app repair_tracker check-history` (or `repair-tracker-admin check-history` on the host) reports every item whose history has no rows, does not start with the item being acquired, has a gap, makes a move the flow does not allow, or ends somewhere other than the item's current status.

## 4. Key flows

### Using a part on a repair

![Use a part](images/use-part-sequence.png)

All the steps run in one database transaction that takes the write lock first (`BEGIN IMMEDIATE`). Taking the stock is a single statement that only succeeds if enough is held, so two people reaching for the last part at the same moment cannot both get it. If the stock is too low, nothing changes and the user sees an error. A test runs two connections against each other to check this.

### The item page

- From the top: the heading and links, the stage bar, the status drop-down, then a two-part layout. The Item and Money details are one panel down the left (24rem wide). On the right, two stacked columns hold Repair seal over Photos and Documents over Label, and Parts used, Status history and the Repair log run the full width of the page below them, under the details panel as well. They are in a separate `.item-wide` block after the two-part layout, so they are not held to the right-hand column. Two fixed columns were used because letting the browser balance the panels with CSS `columns` left an uneven gap.
- Below 75rem the left panel stacks above the right, and below 55rem the two columns become one. The page is not designed for small screens, but a narrow window should not squeeze.
- **The stage bar is display only.** It has no buttons, links or forms. It shows five arrow-shaped stages (Acquired, Diagnosing, Repaired, Listed, Sold), drawn with CSS `clip-path` and no images. Finished stages are ticked and show the date first entered, and the current stage shows days there. Waiting for parts is a hold on Diagnosing, not a stage, because the flow goes Diagnosing, Waiting, Diagnosing. While on hold, Diagnosing turns amber and shows how long. A scrapped item shows the bar greyed out with a red Scrapped marker and date. A sold item has every stage ticked.
- **`stages.build`** takes the status, history, today's date and the time zone, and returns plain data for each stage (state, date, days). It says nothing about what can be clicked, and a test checks that. Dates are UK time, and days are calendar days. A stage entered twice counts from the first time.
- State is not shown by colour alone. Finished stages have a tick and hidden text, the current stage has `aria-current="step"`, and the section has an `aria-label`.
- **Changing status** uses the drop-down below the bar. It carries the CSRF token and the status the person was looking at, so a stale page is refused. When Sold is a choice it also takes the sale price and date, and when Scrapped is a choice a note says it is final. The rules are in `items.change_status`, which refuses a move the flow forbids whatever the page shows.
- **Photos are shown as thumbnails.** The item page shows each photo from `/photos/<id>/thumb`, a JPEG that fits inside 400 x 400 dots (sharp at the 8rem height it is shown at, even on a high resolution screen), and the link around it opens the full size picture in a new tab. A 9 MB phone photo becomes about 15 KB. The `<img>` has `loading="lazy"` so photos further down the page are fetched only when scrolled to.
- **Links to a photo or PDF open in a new tab** (`target="_blank"` with `rel="noopener"`, and hidden text saying so). Downloads and links between app pages stay in the same tab.

### Photo thumbnails

`images.make_thumbnail` does the work, and `views_items.show_photo_thumbnail` serves the result.

- **When.** A thumbnail is made when the photo is uploaded, so the page the person lands on loads quickly, and is also made the first time it is asked for, so photos uploaded before this existed need no migration. It is kept in `uploads/thumbs/<hash>.jpg`, named by the original's hash, so two items using the same photo share one.
- **What it does.** It fits the picture inside 400 x 400 and never enlarges it. It turns a photo that a camera saved on its side the right way up, because the thumbnail has no orientation tag of its own, and the browser shows the original upright. Transparency goes on white, and every colour mode and format (PNG, WebP, JPEG, palette, CMYK) becomes plain RGB. Only the pixels are kept, so the location and camera details a phone writes into a photo do not reach the thumbnail. The original is never changed.
- **Safe with bad files.** A photo with more than 64 million dots is not decoded, which would otherwise use all the memory (a 48 megapixel phone photo is well inside the limit). A damaged file, or any other failure, makes the thumbnail route redirect to the full size photo, so the page still works, only slower. The upload does not fail because a thumbnail could not be made. A JPEG is decoded at reduced size when it is going to be shrunk a lot, which makes big photos faster.
- **Written safely.** The thumbnail is written to a temporary name and renamed, so a power cut or two requests at the same moment never leave or show half a file.
- **Caching.** Every page is sent with `Cache-Control: no-store`, except thumbnails, which are sent as `private, no-cache`. The browser keeps them but asks each time whether they have changed, and Flask answers with a 304 and no body. Thumbnails are named by hash, so a different picture is a different file with a different tag. This matters because a photo's number can be reused after an item is deleted.
- **Not backed up.** Thumbnails are not in `BLOB_FOLDERS`, so backups do not copy them and a restore does not need them. They are made again on demand. `delete-item` removes an item's thumbnails along with its photos.

### The stock page

The component page uses the same layout as the item page (`.item-layout`). A Component panel (code, part number, description, package, location) and a Stock panel (in stock, reorder level, average cost) sit down the left. On the right, two columns hold Receive stock over Stock check, and Documents over Label. The History table runs the full width of the page below them, under the details panel as well, in the same `.item-wide` block. The low-stock warning stays above the layout, across the page. The same styles are used, so the two pages are drawn alike. A test checks, as for the item page, that every part is present once, in the right place, and that the tags are balanced.

### Documents

![Document upload and viewing](images/document-upload-sequence.png)

- The library holds PDFs only, up to 50 MB each. A file is accepted if it starts with the PDF header. It is stored under a name made from the hash of its contents, so the name a user gave it never reaches the disk.
- Each document has a title and tags. Tags are lower case and comma separated, and the library can be filtered by one tag.
- A document opens in the browser's built-in PDF viewer, optionally at a page using the `#page=N` link fragment. Desktop Chrome and Firefox honour it, and the page number is also shown as text beside the link.
- Documents are linked from an item or a component, and each link can carry a page number and a note. Linking a document to an item also adds an entry to the repair log.
- The PDF is served only to signed-in users, with `X-Content-Type-Options: nosniff` and a content security policy that allows nothing. The policy does not use the `sandbox` option, because Chrome's PDF viewer refuses to run inside a sandboxed document. PDFs can contain scripts, and the browser's viewer is what contains them, so only upload files you trust.

### Labels and scanning

![Labels and scanning](images/scan-sequence.png)

- Each item and component has a short code, such as `R-0042` or `C-0107`. The page `/go/R-0042` looks the code up and redirects to the item or component. It also accepts the 12 digit Item ID.
- An item's label has its Item ID in large type and as a Code 128 barcode. A component's has its part number in large type and its `C-` code as the barcode. The `R-` code, make and model, and location are not on the label, for lack of room.
- The label is drawn the way it reads on the item, 320 dots wide and 96 high, which is 40 x 12 mm at the P21's 203 dpi, inside a 14 x 40 mm label. It is pure black and white, because the printer has no grey, and the PNG records 203 dpi. The text is as large as fits across the top (the 12 digit Item ID gets digits about 4 mm tall), shrunk further for a long part number and then cut short with "...". The barcode is 44 dots (5.4 mm) tall along the bottom.
- The barcode is drawn at 2 dots a module (0.25 mm), the largest that fits with the 10 module quiet zones scanners need, so a 12 digit code takes 242 of the 320 dots. A longer label gets 3 dots if it fits. A code too long for 2 dots is refused with a message, and the item or stock page shows that message in place of the image.
- Digit-only codes use Code 128 subset C, two digits to a symbol, and anything else (such as `C-0001`) uses subset B. The encoder is checked against known encodings from an independent library and the standard's symbol table, and every bar of a drawn label is checked against the encoding.
- macOS's own barcode reader decoded labels made by the app, including Item IDs holding `99` (a pair that one common Python Code 128 library drops). The automated tests cannot do this on every machine. Labels printed on the P21 were also read correctly by the real scanner, with no clipping of the text.
- The label is drawn one way only, flat as it reads. The Label box on the item and stock pages holds its heading and the picture, with no links and no explanatory text. The picture is served at `/labels/item/<id>.png` and `/labels/component/<id>.png`, and adding `?download=1` makes it a download named for the Item ID or code. An earlier version could also turn the label a quarter turn either way, which was dropped because the label is a plain rectangle that reads the same either way up.
- The scanner types the characters as if from a US keyboard. Digits and the hyphen come out right on any keyboard layout. Other symbols can come out wrong, which is why only digits and the `C-` code are encoded, and part numbers are not.
- The Add and Edit forms for items and components start with a hidden, disabled submit button. Pressing Enter in a field presses the form's first submit button, so with that one disabled Enter does nothing, and only the Save button saves. This needs no JavaScript.

### Label printing

![Label printing](images/print-sequence.png)

The Print label button under a label sends it to the Nelko P21 from the host (`printer.py`, `views_labels.py`). A browser cannot do this, because the P21 is a Bluetooth Classic serial device, so the host does it.

- **When the button shows.** Only when the host's Python can open Bluetooth serial sockets (it can on Linux, and cannot on a Mac) and a printer address has been saved on the Config page. Otherwise the Label box holds only the picture, as before.
- **The job.** Over a serial connection to channel 1 of the printer's address, the app asks whether the printer is ready, sends one job and closes the connection. The job is a few text lines (`SIZE 14 mm,40 mm`, `GAP 5 mm,0 mm`, `DIRECTION 1,1`, `DENSITY n`, `CLS`, `BITMAP ...`, `PRINT 1`) with the picture in the middle. The commands come from the community project merlinschumacher/nelko-p21-print, which is unofficial. The code here is our own, written from its description.
- **The picture.** The print head is 96 dots wide and the label 320 long, so the picture is 96 wide and 320 high, 12 bytes a row, with a 0 bit printing black. The label the app draws is 320 wide and 96 high, so it is turned a quarter turn first. Which way up the text comes out does not matter on a plain rectangular label, and the barcode reads either way. Tests check where individual dots land, and that turning the result back gives exactly the label.
- **Ready check.** The status byte the printer returns is turned into a plain message: lid open, no labels, out of labels, too hot, busy, paused, and so on. Nothing is sent unless it is ready or only low on battery. If the printer does not answer the question at all, the label is sent anyway, because a printer that cannot be reached would already have failed to connect.
- **One at a time.** The printer takes one Bluetooth connection at a time, and the app has two workers, so a file lock (`printer.lock` in the data folder) makes prints go one after the other. A second print waits up to 10 seconds, then says the printer is busy. The lock is given up whatever happens. The Nelko app on a phone also counts as a connection, and the error message says so.
- **Errors.** Each way of not reaching the printer (no answer in time, refused, not allowed, no Bluetooth) gets its own sentence, and a connection that drops part way is reported. A failed print is not logged and changes nothing. Waits are bounded (10 seconds to connect, 4 for an answer), well inside gunicorn's 60 second limit.
- **Settings.** The address and the print darkness (1 to 15, default 10) are kept in the `settings` table (migration 0010), so a backup holds them. The address is checked against the form `AA:BB:CC:DD:EE:FF` before it is ever used, so it cannot be anything else. Darkness matters because the barcode's bars are only 2 dots wide, and a print that is too dark makes them run together. The Config page has a Check the printer button that asks for the status and battery and prints nothing.
- **Sandbox.** The service's allowed address families gain `AF_BLUETOOTH`, and nothing else. Opening an RFCOMM socket needs no root and no device file, so `PrivateDevices` and the empty capability set stay as they are. The installer adds Ubuntu's `bluez` package, which provides `bluetoothctl` for pairing the printer once.
- **Logging.** Each label sent is recorded in the activity log with who sent it and which label. Saving or removing the printer is logged too.
- **Testing without a printer.** `tests/test_printer.py` runs the real code against `FakePrinter`, a thread at the other end of a connected pair of sockets. It answers the way the printer is documented to and keeps every byte it is sent, so a test checks exactly what would go over the air, including a printer that is not ready, one that does not answer, one that answers in pieces, and one that hangs up. The real Bluetooth socket is checked only for the arguments it is made with. Printing on the real printer has been tried at the default darkness of 10: the quality matches a print from the official Nelko app, and the printed barcodes scan without trouble.

### Search

![Search](images/search-sequence.png)

- **Codes first.** What is typed is trimmed and checked before searching. Exactly 12 digits opens the item with that Item ID, `R-` and digits opens that item, and `C-` and digits opens that component. A code of one of those shapes that matches nothing shows the search page with a message saying so. Anything else is an ordinary search. The same lookup serves `/go/<code>`.
- **Focus.** The search box in the header has `accesskey="s"`, and is focused on the Reports, Items and Stock pages, where a scan is likely.
- Search uses SQLite's built-in FTS5 full-text search, so it needs no extra software. The app stops at start-up with a clear message if the Python in use has an SQLite built without FTS5. Ubuntu's own `python3` includes it.
- There is one search table for each of items, components and documents. An item's table holds its Item ID, make, model, serial number, fault and seal details, and also its whole repair log joined into one column. A search such as "marantz dry joint" can therefore match the make and a log entry together. Automatic log entries are included, so searching for a part number finds the repairs that used it. Component tables hold part number, description, package and location. Document tables hold the title and tags.
- Triggers on the real tables keep the search tables in step. Dropping and rebuilding a table drops its triggers, so any migration that rebuilds one of those tables must create them again. `flask --app repair_tracker reindex-search` rebuilds the search tables from the real data, and a test checks that the trigger-maintained index equals one built from scratch.
- What a person types is never given to the search engine as it stands, because its query language has operators that cause errors. The text is cut into letters and digits, each word is quoted, and each is matched as the start of a word. So "2026" finds 202612010001 and "sn-123" finds SN-12345. Every word must match. Queries are limited to 100 characters and 8 words, and 50 results are shown for each kind.
- Results are ranked best first, with a match in the Item ID or serial number counting for more than one in the log. Matched words are highlighted. The snippet text is escaped piece by piece, so only the fixed highlight tags are markup and nothing typed into a note can become a tag.
- The text inside a PDF is not searched, only its title and tags.

### Sortable lists

An arrow on a column heading shows the sort. The sort is in the page address as `sort` and `dir`, so the back button and bookmarks work.

| Items column (`sort=`) | Sorts by | Notes |
|---|---|---|
| Code (`code`) | Row number | The default, descending, so the newest item is first |
| Item ID (`item_id`) | Item ID | Date acquired, then sequence |
| Make (`make`) | Make, then model | An item with no make sorts last |
| Model (`model`) | Model | Text order, so `2270` sorts before `500` |
| Serial number (`serial`) | Serial number | Blank sorts last |
| Status (`status`) | Position in the workflow | Not alphabetical |
| Acquired (`acquired`) | Date acquired | |
| Sold (`sold`) | Date sold | Items not sold sort last in either direction |
| Price (`price`) | Purchase price | |
| Profit (`profit`) | Profit | Worked out by the same function as the item page. Blank for items that are not sold, which sort last |

- The sort key and direction come from a fixed list in the code (`listing.py`). They are only looked up in that list and never placed in a query. An unknown key or direction gets a 400 error.
- **Sorting is done in Python, not SQL** (`sorting.py`). Profit is worked out by one function, and copying it into SQL would give two calculations that could drift apart. SQLite's NOCASE cannot ignore accents. And the lists are small. The rows are read in Item ID order and sorted, and Python's sort keeps equal rows in their incoming order even when reversed, so ties are in Item ID order in both directions.
- Text sorts ignore capitals, accents and surrounding spaces. A value of nothing (empty text, no date, no profit) goes last in both directions. Zero is a real value and is not treated as missing.
- The status filter works with the sort, and each keeps the other when changed. The default order is the old one, newest first, so the plain list has plain links.
- The **Stock list** sorts by Code, Part number, Location, In stock and Average cost (default Part number ascending), and keeps the low-stock filter. The **Document list** sorts by Title, Size and Added (default Title ascending), and keeps the tag filter.
- Headings carry `aria-sort`, and the arrow is text, not only colour.
- **Filters and paging on the Items list** (`listing.filter_items`, `listing.paginate`, `PAGE_SIZE = 50`). `make` is an exact match that ignores capitals and accents, taken from a drop-down built from the makes in use. `from` and `to` are dates acquired, both inclusive. Rows are filtered, then sorted, then cut into pages, so a sort covers every item. A page past the end shows the last page. A bad date or page number gets a 400. A From date after the To date shows a message and no rows. All of them live in the page address and are kept when the sort changes.

### Reports

![Reports](images/reports-sequence.png)

- The Reports page is at `/reports` (`views_reports.py`, `reports.py`, `charts.py`). It is signed in only, with a year picker. `?year=` is checked, defaults to this year in UK time, and a bad value gives a 400. The first panel shows where items are now (counts by status), the all-time totals and the low-stock count.
- Four charts and tables, each with a CSV download at `/reports/<name>.csv?year=`: money in and out, profit, parts bought and used (with a ranking of parts used and a list of parts not used), and repairs. Downloads use the same formula protection as the other exports.
- **How a figure is counted** is set out at the top of `reports.py`. Money in is the sale price in the month sold. Money out is the purchase price in the month acquired, fees in the month sold, and parts in the month bought (stock received, not opening stock). Profit uses the cost of parts when used and is counted in the month sold. A scrapped item is a loss in the month it was scrapped, made of what was paid and the parts used, and not fees.
- `profit.totals` includes the scrapped loss everywhere, so the Reports page shows a separate scrapped loss line to reconcile. A single item's profit is unchanged.
- **Dates.** `acquired_on` and `sold_on` are dates and are used as they are. Times stored in UTC (a part used, a status change) are converted to UK time before the month is taken, so something done just after midnight lands in the right month. Months with nothing in them show zero.
- **Charts.** `charts.bar_chart` draws grouped bars as an SVG, with a title, a description and a tooltip on each bar. The app's security policy blocks inline styles, so every shape carries a CSS class and the colours are in the stylesheet. Each chart's numbers are also in the table beside it. Values are escaped by building each piece with `Markup('...').format(...)`.

### CSV export

- Three downloads: items, components and stock movements. Items include the costs and the profit, worked out by the same function the item page uses, and a test checks that the two agree.
- Money is plain numbers in pounds with no currency sign, so a spreadsheet can add them up. Times are UTC, as stored. The file starts with a byte order mark so that Excel reads it as UTF-8.
- A spreadsheet treats a cell starting with `=`, `+`, `-` or `@` as a formula, so text from a field could run when the file is opened. Free text that starts with one of those gets a leading apostrophe. Numbers are left alone.

### Deleting a photo, a document or a component
`removal.py` holds the rules and `confirm_delete.html` is the one confirmation page. Each has a GET that shows what will go and a POST (with the CSRF token) that does it, in one write transaction.
- **Photo.** The row goes, and its file and thumbnail go after the commit unless another photo has the same hash. It is recorded in the activity log only, because the repair log is never edited.
- **Document.** The row, its links and its file go. Repair-log notes keep their text, with the document and page cleared, and each linked item gets a log line.
- **Component.** Allowed only if no `parts_used` row and no stock movement naming an item exists. Its other movements and its document links go with it.
- Items are not deletable from the web, and a test checks that no `/items` delete route exists.
### Deleting an item

The web app has no way to delete an item, so the repair log and money records stay permanent. `delete-item` (`cli.py`, rules in `deletion.py`) is an administrator's tool for an item made by mistake. It takes the `R-` code or Item ID and the name of the person doing it, shows what will go, and asks for the Item ID to be typed.

- It runs in one write transaction, so it is all or nothing. A test makes the last step fail and checks that nothing changed.
- The repair log, status history, photo records, document links and parts used are deleted. The stock movements that named the item are kept but no longer point at it, because stock history is never removed.
- By default the parts go back into stock with a "returned" movement in the deleting user's name, so `check-stock` still agrees. `--keep-stock` leaves the quantity alone.
- A photo file is removed from disk only if no other photo record uses the same hash, after the transaction has committed.
- The activity log is kept, with a new line for the deletion. Backups made earlier still hold the item.
- Item rows have no auto-increment, so deleting the newest item lets the next one reuse its `R-` code. The command says so.

### Host status

![Host status](images/host-sequence.png)

`hoststatus.py` works out a snapshot of the host, with no web code. It feeds the Host page (`views_host.py`, `host.html`), the warning banner and the `host-status` command, so all three agree.

- **What it reads.** `/proc/meminfo`, `/proc/loadavg` and `/proc/uptime`, the thermal zones under `/sys/class/thermal/`, `/run/reboot-required`, Ubuntu's `/var/lib/update-notifier/updates-available`, `/etc/os-release`, the disk's size from the operating system, the database and the photo and backup folders. It only reads. The service sandbox allows all of these, because `ProtectSystem=strict` and `ProtectKernelTunables` make folders read-only and do not hide them.
- **Testable.** The parsers take text, and every folder comes from a `Sources` object (the defaults are the real host, and the app's `HOST_PROC_DIR`, `HOST_SYS_DIR`, `HOST_RUN_DIR`, `HOST_UPDATE_NOTIFIER_DIR` and `HOST_OS_RELEASE` settings change them). Tests build sample folders. A reader that finds nothing, as on a Mac where there is no `/proc`, shows "Not available" and never raises.
- **Levels.** Each line is OK, info, warning or problem, and the page says which in words, not only colour. Disk uses the percentage `df` shows (used divided by used plus available, so reserved blocks do not count), warning at 85% and problem at 95%, set by `HOST_DISK_WARN_PERCENT` and `HOST_DISK_ERROR_PERCENT`. Memory warns at 10% available and fails at 5%. Temperature takes the hottest sensor, warning at 80 °C and problem at 95 °C. A restart-needed file is a warning. Load and updates waiting are shown but never warn, because a busy minute is normal and security updates install by themselves.
- **Where the backups are.** The web app does not know the backup folder, which is set in `backup.conf` and read only by the root scripts. The backup tool now records it as `dest` in `backup-status.json`, and a restore keeps the one already recorded. The Host page reads it from there. Until the first backup it says the folder is not known. If the backups and the data are on the same disk (checked by comparing the disks' device numbers), it shows one disk line and says the backups would go with the disk.
- **The banner.** It is worked out on every page a signed-in person opens, in "quick" mode, which reads a few small files and asks the disk its size but does not walk the photo and backup folders. A test checks that. A failed or overdue backup already has its own banner, so it is left out of the host one. `REPAIR_TRACKER_HOST_BANNER=0` turns the banner off. The tests turn it off by default, because it reads the real disk, which could be nearly full where they run.
- **Disk health.** Reading SMART needs root, so `deploy/smart-check.py` runs as root from a timer (10 minutes after each start, then daily), asks `smartctl -j` about each device and writes `smart-status.json` in the data folder, readable by the app's group. The app only reads that file (`smart.py`, `hoststatus._smart_lines`). The collector is a short standard-library Python script with no `jq`. Device names and types are checked against patterns before they reach `smartctl`, a non-zero exit from `smartctl` is normal and is ignored, and the file is written to a temporary name and renamed. The file is treated as untrusted: anything missing or the wrong type is skipped, text is escaped by the template, and serial numbers are never shown. Levels: the disk saying it is failing, or an NVMe critical warning, is a problem. Reallocated, pending or uncorrectable sectors, NVMe wear of 90% or more, spare below its threshold and media errors are warnings. A check 30 or more days old is a warning. A host with no file says "Not checked yet", and one without `smartctl` or disks (such as a virtual machine) says so, neither as a problem.
- **Not included.** There is no history of any figure, because the host is often off and a snapshot is enough.

### The Config page and the sign-in logo

The Config page (`/config`, `views_config.py`) is reached from a Config link in the header, beside the signed-in name, and not from the main navigation. It has a link to the Host page, and panels for the logo and the about information.

- **The logo.** A person uploads a JPEG, PNG or WebP of up to 2 MB. `images.make_logo` decodes it and draws it again as a PNG that fits inside 600 x 300 dots and is never enlarged. A photo saved on its side is turned upright, a transparent background is kept (a logo often has one), and everything else in the file, such as where a photo was taken, is dropped. A picture of more than 64 million dots is refused, as for thumbnails. SVG, GIF and anything that only claims to be a picture are refused, because the type is read from the file's first bytes. What is stored is never the uploaded file. A refused upload changes nothing.
- **Where it is kept.** In the `branding` table (migration 0009), as a BLOB, not a file. The table can hold at most one row (`id` is checked to be 1), so there is one logo. Because it is in the database, backups and restores carry it with everything else. Setting and removing it are logged in the activity log with who did it.
- **The colour scheme.** `themes.py` lists seven schemes, each with four colours: an accent (header, buttons, the current stage), a tint of it, a chip colour for tags and badges, and the page background. The choice is the `theme` row in the `settings` table, the same for every user, and `settings.theme` returns the default for a value that is missing or not a scheme, so a bad value never reaches a page. `base.html` puts the name in `<html data-theme="...">`, and `style.css` has one block per scheme that sets four CSS variables, which the rest of the stylesheet uses. The values are in the stylesheet, not written into the page, because the content security policy does not allow inline styles. A test checks that the stylesheet and `themes.py` agree. Colours with a meaning (green done, red loss, amber warning, the chart colours) are not variables. Every accent gives white text at least 4.5 to 1 contrast, and a test works this out for each scheme. A dark scheme was not offered, because it would mean replacing every fixed colour in the stylesheet and the charts.
- **The favicon.** A person uploads a PNG of up to 2 MB, at least 48 dots on its longest side. `images.make_favicon` accepts only a PNG (by its header, not its name), decodes it and draws it again, so the uploaded file is never kept. A picture that is not square is centred on a clear square, so none of it is cut off. It makes an ICO holding 16, 32 and 48 dots square and a 192 dot PNG. Both are kept in the `favicon` table (migration 0012, one row at most), so a backup holds them. `/favicon.ico` and `/branding/favicon.png` are public, like the logo, because browsers ask for `/favicon.ico` unprompted and the sign-in page needs it. They are sent with the same restrictive policy, `no-cache` and an ETag. The two ETags differ, so a browser cannot be handed the wrong one. Every page links both from `base.html`, with the hash in the address so a new favicon is fetched at once. With no favicon there are no links and the routes give 404. Changes go in the activity log.
- **The one public picture.** The sign-in page is shown before anyone signs in, so `/branding/logo` can be fetched without a login. It is the only page that can, and a test walks every route to check that. It serves only the processed PNG, with `nosniff` and a content security policy that allows nothing. The page says on the Config page that anyone who can reach the app can see it.
- **Caching.** The picture is sent with `Cache-Control: no-cache` and an ETag (the hash of the PNG), so a browser keeps it but asks each time, and gets a 304 with no body if it has not changed. The sign-in page links to it with `?v=` and the first 12 characters of the hash, so a new logo is fetched at once.
- **The sign-in page.** The form sits in a card centred across and down the page, with the logo above the "Repair Tracker: Sign In" heading when there is one. The page's messages, such as a wrong password or a lockout, are shown inside the card so they are centred with it. To allow that, the page template has a `flashes` block that the sign-in page empties and draws itself. Every other page still shows its messages where it always did. The logo is looked up by a template function (`branding_logo`), so the sign-in code is unchanged.
- **About.** The licence name and copyright line are read from the licence text, and the full text is behind a "Read the full licence" disclosure (a plain `details` element, so no JavaScript). The installer copies only the `repair_tracker` folder to the host, so a copy of the top-level `LICENSE` is kept in the package as `LICENSE.txt`, and a test fails if the two differ. A "This copy" panel shows the Python, Flask, Pillow and SQLite versions and the database version, and a "Built with" table lists the main parts and their licences. The text is escaped like everything else.

### HTTPS

![Deployment](images/deployment.png)

`install.sh --https ronalson.local` puts Caddy in front of the app. It is the one piece of the host that is not the app's own code, and it does one job.

- **The path.** A browser connects to Caddy on 443. Caddy answers with a certificate for `ronalson.local` and passes the request on, as plain HTTP, to the app on `127.0.0.1:8080`. Port 80 only redirects to 443. The app listens on the host's own address and nothing else, so Caddy is the only way to it, and the firewall opens 443 and 80 to the home network but not the app's port.
- **Why a local authority.** The name only exists on the home network, so no public authority will sign for it. Caddy makes its own (`tls internal` in `deploy/Caddyfile.template`) and signs a short-lived certificate for the name, renewing it by itself, including after the host has been switched off. The authority's root certificate lasts ten years. Each computer is told once to trust it. Firefox has its own list of authorities, so on Firefox this is an import in its settings. The Config page offers the certificate for download (the installer copies it to `/var/lib/repair-tracker/https/root.crt`) and says how to trust it. Only a file that is plainly a certificate (a PEM block, under 20 kB) is ever served, and the key is never copied.
- **Believing the proxy.** With `REPAIR_TRACKER_HTTPS=1` the app trusts Caddy's `X-Forwarded-Proto` header, and only that one: not the host name and not the address. It is the only way the app can tell whether a request was secure, since Caddy talks to it over plain HTTP. This is safe only because nothing else can reach the app, which is why the installer changes the bind address in the same step. With the setting off, the header is ignored.
- **Cookie and HSTS.** The session cookie is marked `Secure` (and stays `HttpOnly` and `SameSite=Lax`). A `Strict-Transport-Security: max-age=604800` header (a week, `REPAIR_TRACKER_HSTS_SECONDS`) is sent on every response that arrived over HTTPS, and never over plain HTTP. There is no `includeSubDomains` and no `preload`. The week is short so a mistake with the certificate is not locked in. A browser ignores the header when it was shown a certificate warning, so clicking past the warning before trusting the authority does no harm. Raise the time once it works everywhere.
- **The installer.** `--https NAME` accepts only a plain lower case host name, checked before anything runs. It installs `caddy`, keeps a Caddyfile that was there as `Caddyfile.pre-repair-tracker`, writes ours from the template, checks it with `caddy validate` (putting the old one back and stopping if it fails), enables and restarts Caddy, waits for the certificate, copies it for the app, and checks that `https://NAME` answers. It changes `REPAIR_TRACKER_BIND` and `REPAIR_TRACKER_HTTPS` in an existing settings file in place (`set_env`), leaving every other line and the file's owner and mode alone. The firewall step opens 443 and 80 and removes the app port's old rule. Without `--https` nothing changes.
- **Trying it for real.** The template was run through a real Caddy (2.11 on a Mac) with the app behind it. The certificate chained to Caddy's root and named `ronalson.local`, the secure cookie and HSTS header were sent, plain HTTP was redirected, and the downloaded certificate was identical to Caddy's root. Ubuntu 24.04 has Caddy 2.6.2, whose Caddyfile accepts everything the template uses (`skip_install_trust`, `tls internal`, `reverse_proxy`). The installer was then run on the NUC with `--https ronalson.local` and it worked, with Firefox trusting the certificate.
- **Not covered.** The Caddy service and its certificate authority are in `/var/lib/caddy`, which the backups do not hold. A rebuilt host makes a new authority, and each computer has to trust it again.

### Signing in

After signing in the app opens the Items list. A visitor sent to sign in from a particular page, such as a scanned label's address, goes back to that page. The site's address (`/`) counts as no particular page, and redirects to the Items list.

## 5. Security design

| Threat | Control |
|---|---|
| Visitor on wifi reaches the host | Guest wifi on the router. Host firewall (`ufw`) allows the app port only from the home network and SSH only from one address |
| Password guessing | Salted scrypt hashes, an account locks for 15 minutes after 5 failed logins, an unknown username gets the same message and timing as a wrong password, 8-hour session |
| Forged requests | CSRF token on every POST, checked for all routes by one test, and a session cookie marked HttpOnly and SameSite=Lax |
| Someone sees the logo or favicon without signing in | Intended, and said on the Config page. It is the only public page, serves only a re-encoded PNG that cannot run as a page, and a test checks that no other page is open |
| Someone in range of the printer | The P21 pairs without a PIN, so anyone close enough could connect to it, and the app can only send it labels. The host's Bluetooth should not be left discoverable once the printer is paired. The printer address is validated, and only the signed-in pages that print labels use it |
| A page left without a login check | Each page file checks for a login in one place, and a test visits every route to confirm it |
| Malicious upload | Allow only JPEG, PNG, WebP and PDF, check the file header, size limits, store outside the web root under a hash name, serve only to signed-in users with a safe content type and `nosniff` |
| SQL injection | Parameterised queries only. Sort keys come from a fixed list. Search text is cut into plain quoted words before it reaches the search engine. A test checks that no `execute` call is given an f-string or a built-up string, and another sends attack strings to every form, filter and address and checks that no table changes |
| Script injection | Jinja auto-escaping, a strict content security policy, no JavaScript and no inline styles |
| App compromise | Own unprivileged user, no shell, read-only code owned by root, systemd sandbox (`NoNewPrivileges`, `ProtectSystem=strict`, no capabilities, limited sockets), and one writable folder |
| SSH attack | Key-only SSH, root login off, allowed only from the user's computer. The installer will not lock the person installing out |
| Eavesdropping on the network | The app is on the home network only, and with `--https` everything goes over TLS from Caddy, with a secure-only session cookie and HSTS (see HTTPS) |
| Someone with the local authority's key | They could pass for any website to a computer that trusts it. The key is readable only by Caddy, and the authority's certificate should be trusted only on your own computers |
| Supply chain | Few dependencies, apt packages where available, pinned PyPI packages, no npm |
| Unpatched system | `unattended-upgrades` for Ubuntu security fixes |
| Disk failure or ransomware | Backups with generations and checksums, a restore that checks everything first and a way to test it without touching live data. They sit on the same disk, so they do not survive that disk failing or being encrypted unless copied elsewhere |
| A tampered backup folder | Restore verifies every checksum, and treats the manifest as untrusted input |

Residual risk: someone with root access to the host can read everything while it is running, and the backups are not encrypted.

## 6. Deployment

![Deployment](images/deployment.png)

The step-by-step guide is [install.md](install.md). The design decisions are:

- Hardware: Intel NUC5i3RYK with 8 GB RAM and a 111.8 GB SSD. Ubuntu 24.04.5 LTS, Python 3.12.3. The CMOS battery has been replaced.
- The app runs from Ubuntu's own packages: `python3-flask` 3.0.2, `python3-pil` 10.2 and `gunicorn` 20.1. They get security fixes through `unattended-upgrades`, so nothing from PyPI or npm has to be watched. The whole test suite is also run against exactly those versions of Flask, Werkzeug, Jinja2, click, itsdangerous, MarkupSafe and blinker. Pillow is the exception, because 10.2 has no build for the development machine's Python, so Pillow 10.2 itself is checked only by running the tests on the host.
- Code is in `/opt/repair-tracker/app`, owned by root and read-only to the app. Data is in `/var/lib/repair-tracker`, created by systemd (`StateDirectory`) for the app's user and the only place the app can write. Settings are in `/etc/repair-tracker`. A relative `REPAIR_TRACKER_INSTANCE` is made absolute at start-up.
- The app runs as `repairtracker`, a system user with no password, shell or home folder, under gunicorn with 2 workers. systemd restarts it if it fails, and stops trying after 5 failures in 5 minutes. The unit applies `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, kernel and control group protection, `RestrictAddressFamilies` limited to ordinary and local sockets, no capabilities and `UMask=0027`. A system call filter was left out, because it is the kind of setting that can break a program in ways that are hard to see until it is tried on the real host.
- gunicorn is started with `--preload`, so the app, and therefore any database migration, runs once before the workers are created. A file lock in `db.migrate` also makes sure that two processes starting at the same time cannot both run a migration.
- The installer is `deploy/install.sh`. It can be run again to upgrade. It never overwrites settings, copies the database before an upgrade (the last three copies are kept), and has a `--dry-run` mode that prints every command and changes nothing. The safety copy runs from the freshly installed code, because the folder the install was started from may be in a home folder the app's user cannot enter. The firewall and SSH steps need explicit addresses, so it never guesses. Before the firewall is switched on it checks every open SSH session, and refuses if any of them would be cut off. The SSH rule is added before the firewall is enabled. Turning off SSH passwords is offered only when the login has a key to fall back on, and is checked with `sshd -t` and undone if that fails.
- `deploy/uninstall.sh` (installed as `repair-tracker-uninstall`) reverses the installer. It stops and disables the units, removes them, the program, the commands and `/etc/repair-tracker`, and restores the Caddyfile kept as `.pre-repair-tracker` (or removes its own and stops Caddy). It keeps the data and backups unless `--delete-data` or `--delete-backups` is given, and then asks for a typed phrase unless `--yes` is also given. A folder is deleted only if its path is absolute, has no `..` and is named `repair-tracker`. A command link is removed only if it points into the program folder. The firewall rules (`--lan`) and the SSH settings (`--restore-ssh`) are changed only on request, because the second makes the host less safe. It never removes packages, and it removes the `repairtracker` user only when the data is deleted. The script is read through to the end before its own folder is removed.
- The firewall is `ufw`: deny incoming, allow outgoing, SSH from one address, and the home network allowed to reach either the app port (plain HTTP) or ports 443 and 80 (with `--https`).
- The host is powered on and off often. SQLite WAL mode and a clean service shutdown protect the data. A UPS is the only complete protection against sudden power loss.

## 7. Backup and restore

![Backup flow](images/backup-sequence.png)

- A systemd timer runs the backup 5 minutes after every start (`OnBootSec`) and then daily while the host stays on (`OnUnitActiveSec`). A monotonic timer is used because a calendar timer with `Persistent=true` would also fire at boot after a missed run and could make two backups close together. A backup made less than 6 hours ago is skipped.
- The work is split so that as much as possible is tested Python. `deploy/backup.sh` and `deploy/restore.sh` run as root and only make the backup folder (`/var/backups/repair-tracker`, mode 0750, owned by the app's user) and stop and start the app for a restore. Everything that touches data is `repair_tracker/backup.py`. `BACKUP_DIR` in `backup.conf` can point at another disk.
- **Second copy.** If `BACKUP_COPY_DIR` is set, `backup.sh` runs the same tool again into that folder with `--no-status`, so only the first run writes the status file, then records a failure itself if the second run fails. The folder must exist (it is never created), must be a mount point unless `BACKUP_COPY_ANY_FOLDER=1`, and must not be the first folder. It keeps its own generations, gets `--force` if given, and is skipped if the first backup failed. A restore from it uses `--source-dir`.
- The copying runs as the app's own user, not as root. A root process that opened the SQLite database could leave root-owned `-wal` and `-shm` files in the data folder, which would stop the app opening its own database. The backup folder is handed to the app user before each run and each restore, because on a rebuilt host the app user may have a different number.
- The database is copied with SQLite's backup function, which is safe while the app is running, then switched out of WAL mode so the copy is a single file, and checked with `PRAGMA integrity_check`.
- Photos and PDFs are stored once under `blobs/`, named by their hash, and are copied only if missing or the wrong size. Each backup is a folder under `generations/` holding the database copy and a `manifest.json` listing every file with its checksum. The newest 10 are kept. Photos and documents are never deleted by pruning, since later backups may still use them.
- A backup is built in a temporary folder and renamed into place when complete, so a power cut leaves nothing that looks finished. Leftover temporary folders more than a day old are cleared.
- A damaged live file (one whose contents do not match its name) is skipped and reported, and the rest of the backup still happens.
- `backup.py` writes `backup-status.json` in the data folder after every run, and the app reads it. A failed backup, a backup that skipped something, or no success for 30 days shows a warning at the top of every page. The installer writes a "no backup yet" status, so a missing backup is never silent. The exit code 3 means "stopped on a problem it understands and has reported", so the shell can tell it from a crash.
- A restore checks the whole backup, every file against its checksum and the database against `quick_check`, before touching anything. The manifest is treated as untrusted: every file name in it is checked against the allowed folders, file types and hash format. The database it replaces is moved aside to `before-restore-...`, never deleted. After a restore the app shows a warning until a new backup is made.
- `restore.sh` stops the app first and starts it again afterwards, even if the restore fails. It will not run without a person to confirm or `--yes`. `--data-dir` restores into a scratch folder without touching the running app, which is how to test a restore.

## 8. Testing

- Unit tests for money, stock deduction (including the "not enough stock" case), status changes, profit, search, sorting, the stage bar, reports, charts and the barcode encoder.
- A test that component quantity equals the sum of its stock movements, and that `check-stock` finds books that have been edited by hand. A test that each item's history agrees with its status.
- A concurrency test, with two connections racing for the last part.
- A migration test that upgrades a database that already holds data, including the status history rebuilt from the activity log.
- Login, CSRF and upload tests, including rejected file types. A test walks every route to check that each needs a login and each POST needs a CSRF token.
- Page tests for HTTPS (the secure cookie, believing only the proxy's scheme, HSTS on every response and only over HTTPS, and the certificate download), installer tests for `--https` (the plan, the firewall, host name checks, the template, `set_env`) and a real `caddy validate` where Caddy is installed.
- Tests for the Items filters and paging, the status history panel, the no-serial option, the new transition, and the three deletions with each rule that blocks or keeps something.
- SQL injection tests: attack strings sent to the item, component, note, document, stock, sign-in, search, filter, sort and settings inputs, checking that the text is stored as typed, that no table changes size when it should not, and that nothing gives a server error. A test reads the code and fails if any `execute` call is given a built-up string.
- Tests for the colour scheme: every scheme's contrast, the stylesheet agreeing with `themes.py`, a bad stored value, choosing and changing back, the sign-in page, and login and CSRF.
- Tests for the favicon: the ICO sizes, clear backgrounds, square padding for wide and tall pictures, the size limits, PNG-only, damaged and oversize files, replacing and removing, the public routes and their caching, the links on every page, and login and CSRF on the two forms.
- Tests for disk health: every level boundary, bad and missing fields, the Host page and banner, the model name being escaped, the collector run for real against a fake `smartctl` (including bad device names, a missing `smartctl` and the permissions of the file) and the unit files.
- Uninstall tests that run the script for real against a pretend host: what it keeps and removes, the folder-name guard, links that are not its own, both Caddyfile cases, the firewall and SSH options, running it twice, and the typed phrase on a pseudo terminal.
- Page tests for the layout (every panel present once, every tag closed), the new-tab links, the stage bar having nothing to click, the forms ignoring Enter and insisting on their required details, the scan lookup, and every report and download.
- Host status tests that build sample `/proc`, `/sys` and `/run` folders, check every level boundary and that nothing is written, and check the page, the banner and the command.
- Label tests that check every bar of a drawn label against the encoding.
- Printer tests against a pretend printer (see Label printing), and tests that the Print label button, the Config panel and the settings behave.
- Shell script tests that run `install.sh`, `backup.sh` and `restore.sh` with fake `runuser`, `systemctl` and similar commands and check what they did and in what order.
- `scripts/load_test_data.py` fills a database with made-up data (36 items, 15 parts and 4 documents over 18 months) for trying the app on a development machine. A test runs it and then loads every page.
- GitHub Actions runs everything on every pull request, with lint, `bandit`, `pip-audit`, `shellcheck` and a secret scan.
- Checked by hand: labels printed on the P21 scan correctly with the real scanner and are not clipped.

## 9. Code layout
### Reading the code
The README promises code that is clear and readable, and `tests/test_code_readability.py` holds the code to it, so a new function that breaks these rules fails the build.
- Every module, class, function and method has a short docstring: one line saying what it does, and at most four lines in all (for example, what a returned tuple holds). A function inside another function gets a `#` line instead.
- Comments are one line, and only where the reason is not obvious: a lock, a limit, a safety check, or a unit such as pence.
- Names are words. Nothing is shorter than three characters, apart from `_`, `db` (a database connection) and `OK` (a status level). A colour is `red`, `green` and `blue`, not `r`, `g` and `b`.
- Flask's per-request storage object, which its documentation calls `g`, is imported as `request_state`. The signed-in person is `request_state.user` in Python and `current_user` in the templates. A blueprint is called `blueprint`.
- Templates start with a comment saying what page they are and what they expect, and `style.css` is in headed sections.

| File | Job |
|---|---|
| `repair_tracker/__init__.py` | Creates the app, loads the secret key, runs migrations, sets security headers |
| `db.py` | Connections, migrations and `write_transaction` |
| `auth.py`, `csrf.py`, `users.py` | Login, lockout, CSRF tokens, creating users |
| `items.py`, `status.py`, `images.py` | Item rules, the status flow, photo checks and storage, and photo thumbnails |
| `stock.py`, `money.py`, `profit.py` | Stock rules, money in pence, profit |
| `documents.py` | The PDF library, tags and document links |
| `history.py`, `stages.py` | The status history table, and what the stage bar shows, without any web code |
| `sorting.py`, `listing.py` | Sorting by a clicked heading, and the columns and rows of the lists |
| `search.py`, `export.py` | Full-text search and code lookup, and the CSV downloads |
| `reports.py`, `charts.py` | The Reports figures, and the SVG bar charts |
| `barcode.py`, `labels.py` | The Code 128 encoder, and drawing the label images |
| `printer.py`, `settings.py` | Printing a label over Bluetooth with no web code, and the settings kept in the database (the printer's address and darkness) |
| `backup.py` | Backups, restores and the status file, run on its own with `python3 -m repair_tracker.backup` |
| `themes.py` | The colour schemes, and the contrast check |
| `branding.py`, `about.py`, `views_config.py` | The sign-in logo and the favicon (rules and the pages for them), and the licence and version facts on the Config page |
| `cli.py` | `create-user`, `check-stock`, `check-history`, `reindex-search`, `delete-item` and `host-status` commands |
| `hoststatus.py`, `views_host.py` | The host snapshot (disk, memory, load, temperature, updates, backups), and the Host page |
| `deletion.py` | Deleting an item and what hangs off it, for the `delete-item` command only |
| `removal.py` | The rules for deleting a photo, a document or a component from the web |
| `smart.py` | What each disk's SMART answer means, and reading the collector's file |
| `views_items.py`, `views_stock.py`, `views_documents.py`, `views_search.py`, `views_labels.py`, `views_reports.py` | Web pages. They read the form, call the rules and show the result |
| `wsgi.py` | The entry point gunicorn uses |
| `deploy/` | The installer, uninstaller, backup and restore scripts, the disk health collector, systemd units, the Caddyfile template and example settings |
| `scripts/` | Development helpers, such as `load_test_data.py`. Not installed on the host |

## 10. Risks and open items

| Item | Note |
|---|---|
| Printer protocol is unofficial | It was reverse engineered by a community project and may change if Nelko updates the firmware. Printing has been checked on a real P21. The image download stays as the fallback |
| One Bluetooth connection | The printer accepts one link at a time. If the Nelko app on a phone is connected, printing fails with a message saying so |
| Bluetooth on the host | The NUC's controller is visible to `bluetoothctl`. Confirm it can reach the printer from where the printer sits. Bluetooth reaches about 10 metres, less through walls |
| Scanner behaviour | The scanner must be in keyboard mode and send Enter. A keyboard-mode scanner types into whichever field has focus, so a scan while a note is being typed would put the code in the note |
| Backups on the same disk | A failed disk loses the data and the backups together. Set `BACKUP_COPY_DIR` to a mounted USB disk so each backup is copied there too, and test restores. |
| First backup and restore on a new host | The backup and restore code is tested, but a backup should be made and a restore tried on each new host before relying on it. Copy the backup folder off the host's disk |
| Plain HTTP until `--https` is used | Without it the sign-in travels unencrypted across the home network |
| Trusting the local authority | Each computer must trust Caddy's root certificate once, and Firefox needs it imported in its own settings. Until then the browser warns. A rebuilt host makes a new authority |
| Name resolution | The certificate is for `ronalson.local` only, so opening the app by its IP address warns. Bonjour finds `.local` names on a Mac |
| Python without FTS5 | A Python whose SQLite lacks FTS5 cannot run the app. Ubuntu's does not have this problem |
| Pillow version | The tests ran on Pillow 13 on a Mac. Ubuntu's `python3-pil` is 10.2. The code uses only features present in 10.1 and later, but run the tests on the host to confirm |
| HEIC photos | Photos in HEIC format are refused |
| PDF viewing in browsers | Check the built-in viewer on desktop Chrome, Firefox and Safari, including opening at a page |
| Disk health depends on the hardware | The collector is tested against sample `smartctl` output. A virtual disk, or a disk behind some USB and RAID adapters, may report no figures, and the page says so |
| Older records with blanks | Items without a serial number or parts without a location from before the rule cannot be re-saved until filled in |

## 11. After installing
Also in `scope.md`.
1. **Make sure the backups are safe.** On the host run `check-history`, make a backup, test a restore, and set `BACKUP_COPY_DIR` so a copy is made off the host's disk.
2. **Try the uninstall plan.** `repair-tracker-uninstall --dry-run` prints what it would do and changes nothing.

No further features are planned.
