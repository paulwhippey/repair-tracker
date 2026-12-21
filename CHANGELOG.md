# Changelog

## 1.0.0

The first release. The app is complete and in daily use on a home network.

### Repairs and items
- Items move through acquired, diagnosing, waiting for parts, repaired, listed, sold and scrapped, with a stage bar, a full status history panel (who and when) and a repair log of notes and photos.
- Item IDs in the form YYYYMMDDSSSS, an optional "no serial number" tick, and a repair seal record.
- Profit per item, with scrapped items counted as a loss.
- The Items list sorts by any column, filters by status, make and date acquired, and shows 50 at a time.
- Photos (with thumbnails), and a delete button for a photo, a document, or a component that was never used. Items are deleted only by the `delete-item` command.

### Stock and documents
- Components with location, reorder level and average cost. Receive stock takes a Quantity and a Price Each. Using a part deducts it, and stock can never go below zero.
- A PDF library with tags, linked to items and components, opened in the browser's viewer.

### Reports, search and labels
- Reports for a chosen year (money, profit, parts, repairs per month) with SVG charts and CSV downloads.
- Search across items, logs, components and documents.
- 14 x 40 mm Code 128 labels for the Nelko P21, printed over Bluetooth from the host. The search box opens a record from a scanned code.

### Config and host
- A Config page with a choice of seven colour schemes, the sign-in logo, a favicon made from an uploaded PNG, the label printer settings, the licence and version facts, and the HTTPS certificate download.
- A Host page and warning banner for disk, memory, temperature, updates, backups and disk health (SMART).
- An installer for Ubuntu 24.04 with a firewall, key-only SSH, a sandboxed service, automatic updates and optional HTTPS through Caddy, and an uninstall script.
- Automatic backups after each boot, with checksums, a checked restore, and an optional second copy on another disk.

### Design limits
- No JavaScript. Money is held in pence. Two users with the same permissions. For use on a home network only.
