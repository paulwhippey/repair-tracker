#!/usr/bin/env python3
"""Fill a Repair Tracker database with made-up data, for trying the app out on a Mac.

    python3 scripts/load_test_data.py                  # into ./instance-demo
    python3 scripts/load_test_data.py --reset          # wipe ./instance-demo first
    python3 scripts/load_test_data.py --instance PATH  # use another folder

Then run the app against that folder:

    REPAIR_TRACKER_INSTANCE=instance-demo flask --app repair_tracker run

Sign in as alice or bob, with the password printed at the end.

Data is made through the app's own code, then dated back about 18 months. The same --seed
gives the same data.
Development only. It refuses folders under /var, /opt or /etc, and a database that already
has items unless --reset is given.
"""

import argparse
import io
import random
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw  # noqa: E402

from repair_tracker import (  # noqa: E402
    create_app,
    db,
    documents,
    images,
    items,
    status,
    stock,
    users,
)

SEAL = "Warranty seal over the left rear screw"
PASSWORD = "test-password-123"
USERNAMES = ("alice", "bob")
# Real installations live here, so the script will not run in them.
FORBIDDEN_PARENTS = ("/var", "/opt", "/etc", "/usr", "/System", "/Library")

# make, model, fault, typical purchase price in pounds
ITEMS = [
    ("Marantz", "2270", "No sound from the right channel", 180),
    ("Marantz", "2230B", "Dial lamps out, crackly volume control", 120),
    ("Technics", "SL-1200 MK2", "Pitch control stuck, motor hums", 160),
    ("Technics", "SL-1500", "Tonearm will not return", 90),
    ("Pioneer", "SX-780", "Blows fuses when switched on", 75),
    ("Pioneer", "SX-1250", "One channel distorted", 350),
    ("Sansui", "AU-7700", "Protection relay clicks and cuts out", 220),
    ("Sansui", "G-5500", "No power", 85),
    ("Yamaha", "CA-1000", "Hum on all inputs", 140),
    ("Yamaha", "CR-800", "Tuner drifts, dial cord snapped", 95),
    ("Sony", "TA-1120", "Intermittent left channel", 130),
    ("Sony", "TC-K555ESR", "Capstan belt perished, will not play", 70),
    ("Revox", "A77", "Pinch roller hard, tape speed wrong", 300),
    ("Revox", "B77", "Reels do not turn", 260),
    ("Nakamichi", "Dragon", "Auto azimuth does not move", 420),
    ("Nakamichi", "BX-300", "Eats tapes", 110),
    ("Quad", "33", "No output on the aux input", 150),
    ("Quad", "303", "Hum, one channel low", 120),
    ("Rega", "Planar 3", "Bearing noise and slow speed", 100),
    ("Linn", "LP12", "Motor will not start", 280),
    ("Akai", "GX-266", "Record button will not latch", 125),
    ("Akai", "AA-1030", "Crackle when the balance is moved", 80),
    ("Denon", "DRA-800", "Standby light on, no power", 115),
    ("Denon", "DP-47F", "Platter does not spin", 95),
    ("Luxman", "L-430", "Relay clicks, no output", 190),
    ("Kenwood", "KA-7300", "Blown output transistors", 90),
    ("Kenwood", "KT-7500", "No FM, AM works", 60),
    ("Harman Kardon", "HK-730", "Dead on the left side", 150),
    ("Sharp", "RT-3388", "Cassette door will not open", 40),
    ("Tandberg", "TCD-3014", "Wow and flutter", 175),
    ("Dual", "CS-505", "Tonearm sticks, lid hinge broken", 55),
    ("NAD", "3020", "Crackly speaker relay", 45),
    ("Rotel", "RA-1412", "Distorted at low volume", 100),
    ("Teac", "A-3340S", "Takeup reel stalls", 340),
    ("Fisher", "500-C", "Hum and weak output", 230),
    ("Bang & Olufsen", "Beogram 4000", "Tracks inwards, will not return", 200),
]

# part number, description, package, location, unit cost in pence, minimum, opening stock
PARTS = [
    ("CAP-4700u-63", "Electrolytic capacitor 4700uF 63V", "can", "Drawer A1", 385, 4, 20),
    ("CAP-100n-X2", "Film capacitor 100nF X2", "radial", "Drawer A2", 45, 10, 60),
    ("CAP-10u-50", "Electrolytic capacitor 10uF 50V", "radial", "Drawer A3", 22, 20, 120),
    ("TR-2SC1943", "NPN power transistor 2SC1943", "TO-3P", "Drawer B1", 495, 4, 14),
    ("TR-2SA1943", "PNP power transistor 2SA1943", "TO-3P", "Drawer B1", 510, 4, 14),
    ("TR-BC546", "NPN transistor BC546", "TO-92", "Drawer B2", 12, 20, 100),
    ("FUSE-T2A", "Fuse 2A time delay 20mm", "glass", "Drawer C1", 30, 10, 40),
    ("LAMP-8V", "Dial lamp 8V 80mA", "bayonet", "Drawer C2", 120, 6, 18),
    ("BELT-CAP-180", "Cassette capstan belt 180mm", "belt", "Drawer D1", 150, 4, 12),
    ("BELT-TT-405", "Turntable belt 405mm", "belt", "Drawer D1", 380, 3, 9),
    ("POT-50K-A", "Volume potentiometer 50k log dual", "9mm", "Drawer E1", 650, 2, 6),
    ("RELAY-24V", "Speaker protection relay 24V", "PCB", "Drawer E2", 420, 3, 8),
    ("DIAL-CORD", "Dial cord, 2 m", "reel", "Drawer D2", 300, 2, 5),
    ("SW-ROTARY-4P", "Rotary selector switch 4 pole", "panel", "Drawer E3", 980, 1, 3),
    ("IC-LM3886", "Power amplifier IC LM3886", "TO-220", "Drawer B3", 640, 2, 4),
]
# Parts that end up below their minimum, so the low-stock list has something in it.
RUN_LOW = {"CAP-4700u-63": 2, "BELT-CAP-180": 1, "RELAY-24V": 1}
# Parts that are never used, so "parts not used" has something in it.
NEVER_USED = {"SW-ROTARY-4P", "IC-LM3886"}

NOTES = [
    "Case is clean apart from a few scratches on the top panel.",
    "Cleaned all the switches and pots with contact cleaner.",
    "Measured the supply rails. Both are within a few percent.",
    "Customer photos show the fault, but it is not as bad as described.",
    "Bias needs setting once everything has warmed up.",
    "Tested for an hour on the bench, no further problems.",
    "Needs a new set of feet before listing.",
    "Found a dry joint on the main board and re-soldered it.",
]


def stamp(day: date, hour: int = 10) -> str:
    """Return a stored time for that day. Mid-morning UTC is the same UK day all year."""
    return f"{day.isoformat()}T{hour:02d}:30:00Z"


def last_id(conn, table: str, where: str, args: tuple) -> int:
    """Return the highest id in the table among rows matching where (the row just added).
    The table and where text come from this script, never from a person.
    """
    return conn.execute(f"SELECT MAX(id) FROM {table} WHERE {where}", args).fetchone()[0]  # noqa: S608


def set_time(conn, table: str, row_id: int, when: str) -> None:
    """Set a row's created_at to when, so the data looks as if it was entered earlier."""
    conn.execute(f"UPDATE {table} SET created_at = ? WHERE id = ?", (when, row_id))  # noqa: S608
    # Commit now: the app's functions start their own transaction.
    conn.commit()


def make_pdf(title: str, pages: int = 3) -> bytes:
    """Make a small valid PDF with a few pages of plain text."""
    objects: list[bytes] = []

    # Add one PDF object and return its number (from 1).
    def add(body: str) -> int:
        objects.append(body.encode("latin-1"))
        return len(objects)

    font = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids = []
    placeholder = len(objects) + 1 + 2 * pages  # number the Pages object will get
    for number in range(1, pages + 1):
        text = f"BT /F1 18 Tf 72 720 Td ({title} - page {number}) Tj ET"
        content = add(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        page_ids.append(
            add(
                f"<< /Type /Page /Parent {placeholder} 0 R /MediaBox [0 0 595 842] "
                f"/Contents {content} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>"
            )
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    pages_id = add(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>")
    assert pages_id == placeholder
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def make_photo(label: str, colour: tuple[int, int, int]) -> bytes:
    """Make a plain coloured 640 by 480 PNG with the label written on it in white."""
    picture = Image.new("RGB", (640, 480), colour)
    ImageDraw.Draw(picture).text((24, 24), label, fill=(255, 255, 255))
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def plan_timeline(rng: random.Random, acquired: date, today: date) -> list[tuple[str, date]]:
    """Plan the statuses an item went through and when, as (status, date) pairs, up to today."""
    kind = rng.choices(
        ["sold", "scrapped", "listed", "repaired", "waiting", "diagnosing", "acquired"],
        weights=[55, 6, 10, 6, 6, 9, 8],
    )[0]
    day = acquired
    steps: list[tuple[str, date]] = [("acquired", day)]

    # Move on low to high days and record the new status.
    def advance_to(new: str, low: int, high: int) -> None:
        nonlocal day
        day = day + timedelta(days=rng.randint(low, high))
        steps.append((new, day))

    if kind == "acquired":
        return steps
    advance_to("diagnosing", 0, 4)
    if kind == "diagnosing":
        pass
    elif kind == "scrapped":
        advance_to("scrapped", 2, 14)
    else:
        if kind == "waiting" or rng.random() < 0.3:
            advance_to("waiting_for_parts", 1, 5)
            if kind != "waiting":
                advance_to("diagnosing", 5, 21)
        if kind != "waiting":
            advance_to("repaired", 3, 25)
            if kind in ("listed", "sold"):
                advance_to("listed", 1, 6)
            if kind == "sold":
                advance_to("sold", 3, 60)
    return [step for step in steps if step[1] <= today]


def check_target(instance: Path, reset: bool) -> None:
    """Exit if the folder is in a forbidden place. With reset, delete its database and uploads."""
    resolved = instance.resolve()
    # On a Mac /var links to /private/var, so check the typed path too.
    typed = str(instance.absolute())
    if any(
        path.startswith(prefix) for path in (str(resolved), typed) for prefix in FORBIDDEN_PARENTS
    ):
        sys.exit(f"Refusing to use {resolved}. This script is for a development machine.")
    if reset:
        for name in ("repair_tracker.db", "repair_tracker.db-wal", "repair_tracker.db-shm"):
            (resolved / name).unlink(missing_ok=True)
        shutil.rmtree(resolved / "uploads", ignore_errors=True)


def main() -> None:
    """Read the command line, make the data, then check it is consistent."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--instance", default="instance-demo", help="folder for the data")
    parser.add_argument(
        "--reset", action="store_true", help="delete its database and uploads first"
    )
    parser.add_argument("--seed", type=int, default=2026, help="the same seed gives the same data")
    parser.add_argument("--items", type=int, default=len(ITEMS), help="how many items (up to 36)")
    args = parser.parse_args()
    instance = Path(args.instance)
    check_target(instance, args.reset)
    rng = random.Random(args.seed)
    today = date.today()

    app = create_app({"SECRET_KEY": "demo"}, instance_path=str(instance.resolve()))
    conn = db.connect(app.config["DATABASE"])
    if conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]:
        sys.exit(f"{instance} already has items. Run again with --reset to start over.")
    upload_dir = app.config["UPLOAD_DIR"]

    # Users.
    ids = []
    for name in USERNAMES:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
            ids.append(
                conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]
            )
        else:
            ids.append(users.create_user(conn, name, PASSWORD))

    # Pick a random user, to spread the work between them.
    def someone() -> int:
        return rng.choice(ids)

    # Stock: opening stock and restocks, dated across the period.
    start = today - timedelta(days=545)
    component_ids: dict[str, int] = {}
    for part, description, package, location, cost, minimum, opening in PARTS:
        component_id = stock.create_component(
            conn,
            ids[0],
            {
                "part_number": part, "description": description, "package": package,
                "location": location, "min_quantity": minimum,
                "quantity": opening + 40, "unit_cost_pence": cost,
            },
        )  # fmt: skip
        component_ids[part] = component_id
        set_time(
            conn,
            "stock_movements",
            last_id(conn, "stock_movements", "component_id = ?", (component_id,)),
            stamp(start),
        )
        for _ in range(rng.randint(0, 3)):
            when = start + timedelta(days=rng.randint(30, 500))
            if when > today:
                continue
            stock.receive(
                conn, someone(), component_id, rng.randint(5, 20),
                max(1, round(cost * rng.uniform(0.85, 1.15))), "Restock order",
            )  # fmt: skip
            movement = last_id(conn, "stock_movements", "component_id = ?", (component_id,))
            set_time(conn, "stock_movements", movement, stamp(when))
    conn.commit()
    usable = [name for name in component_ids if name not in NEVER_USED]

    # Items.
    chosen = ITEMS[: max(1, min(args.items, len(ITEMS)))]
    acquired_days = sorted(rng.sample(range(0, 520), len(chosen)), reverse=True)
    item_rows: list[tuple[int, str, str]] = []
    for (make, model, fault, typical), days_ago in zip(chosen, acquired_days, strict=True):
        acquired = today - timedelta(days=days_ago)
        timeline = plan_timeline(rng, acquired, today)
        user = someone()
        purchase = round(typical * rng.uniform(0.75, 1.25)) * 100
        item_id = items.create_item(
            conn, user,
            {
                "make": make, "model": model, "fault": fault,
                "serial_number": f"{rng.choice('ABCDEFGH')}{rng.randint(10000, 99999)}",
                "seal_details": SEAL if rng.random() < 0.3 else "",
                "purchase_pence": purchase,
                "fees_pence": 0,
                "acquired_on": acquired.isoformat(),
            },
        )  # fmt: skip
        set_time(
            conn,
            "status_changes",
            last_id(conn, "status_changes", "item_id = ?", (item_id,)),
            stamp(acquired),
        )
        current = "acquired"
        parts_done = False
        for new, when in timeline[1:]:
            if new in ("repaired", "scrapped") and not parts_done:
                parts_done = True
                for part in rng.sample(usable, rng.randint(1, 3)):
                    try:
                        stock.use_part(conn, user, item_id, component_ids[part], rng.randint(1, 2))
                    except ValueError:
                        continue
                    when_used = max(acquired, when - timedelta(days=rng.randint(0, 3)))
                    set_time(
                        conn,
                        "parts_used",
                        last_id(conn, "parts_used", "item_id = ?", (item_id,)),
                        stamp(when_used, 11),
                    )
                    set_time(
                        conn,
                        "stock_movements",
                        last_id(conn, "stock_movements", "item_id = ?", (item_id,)),
                        stamp(when_used, 11),
                    )
                    set_time(
                        conn,
                        "notes",
                        last_id(conn, "notes", "item_id = ?", (item_id,)),
                        stamp(when_used, 11),
                    )
            sale = sold_on = None
            if new == "sold":
                # Price in pence: a multiple of 500 (5 pounds), 1.3 to 2.4 times the cost.
                parts_cost = stock.parts_cost(conn, item_id)
                sale = round((purchase + parts_cost) * rng.uniform(1.3, 2.4) / 500) * 500
                sold_on = when.isoformat()
            items.change_status(conn, user, item_id, new, current, sale, sold_on)
            set_time(
                conn,
                "status_changes",
                last_id(conn, "status_changes", "item_id = ?", (item_id,)),
                stamp(when),
            )
            set_time(conn, "notes", last_id(conn, "notes", "item_id = ?", (item_id,)), stamp(when))
            current = new
        if current == "sold":
            fees = round(sale * rng.uniform(0.06, 0.13))
            conn.execute("UPDATE items SET fees_pence = ? WHERE id = ?", (fees, item_id))
            conn.commit()
        if len(timeline) > 1 and rng.random() < 0.7:
            items.add_note(conn, user, item_id, rng.choice(NOTES))
            note_day = rng.choice(timeline[1:])[1]
            set_time(
                conn,
                "notes",
                last_id(conn, "notes", "item_id = ?", (item_id,)),
                stamp(note_day, 15),
            )
        if rng.random() < 0.6:
            data = make_photo(
                f"{make} {model}",
                (rng.randint(30, 140), rng.randint(30, 140), rng.randint(30, 140)),
            )
            sha = images.store(upload_dir, data, "png")
            items.add_photo(conn, user, item_id, sha, "png", "image/png", len(data))
        last_day = timeline[-1][1]
        conn.execute(
            "UPDATE items SET created_at = ?, updated_at = ? WHERE id = ?",
            (stamp(acquired), stamp(last_day), item_id),
        )
        conn.commit()
        item_rows.append((item_id, make, current))

    # Make some parts run low.
    for part, wanted in RUN_LOW.items():
        component = stock.get_component(conn, component_ids[part])
        if component["quantity"] > wanted:
            stock.adjust(
                conn, ids[0], component_ids[part], wanted, "Stock check, found fewer than expected"
            )
            movement = last_id(conn, "stock_movements", "component_id = ?", (component_ids[part],))
            set_time(conn, "stock_movements", movement, stamp(today - timedelta(days=3)))
    conn.commit()

    # Documents, linked to items and a part.
    library = [
        ("Marantz 2270 service manual", "marantz, service-manual", "Marantz"),
        ("Technics SL-1200 service manual", "technics, service-manual", "Technics"),
        ("Pioneer SX-780 schematic", "pioneer, schematic", "Pioneer"),
        ("Electrolytic capacitor datasheet", "datasheet, capacitor", None),
    ]
    for title, tags, make in library:
        data = make_pdf(title)
        sha = images.store(upload_dir, data, "pdf", folder="documents")
        document_id = documents.create_document(
            conn, ids[0], {"title": title, "tags": documents.normalise_tags(tags)}, sha, len(data)
        )
        if make:
            for item_id, item_make, _ in item_rows:
                if item_make == make:
                    documents.add_link(
                        conn, ids[0], document_id, item_id=item_id, page=2, note="Power supply"
                    )
        else:
            documents.add_link(
                conn, ids[0], document_id, component_id=component_ids["CAP-4700u-63"]
            )
    conn.commit()

    # Imported late, after the path is set. Rebuild search because items were added directly.
    from repair_tracker import search  # noqa: PLC0415

    search.rebuild_index(conn)
    problems = stock.check_consistency(conn)
    from repair_tracker import history  # noqa: PLC0415

    problems += history.check_consistency(conn)
    conn.close()
    if problems:
        sys.exit("The data was made, but these checks failed:\n" + "\n".join(problems))

    counts = {
        name: sum(1 for _, _, final in item_rows if final == name) for name in status.STATUSES
    }
    print(
        f"Made {len(item_rows)} items, {len(PARTS)} parts and {len(library)} documents "
        f"in {instance}."
    )
    print(
        "Items by status: "
        + ", ".join(f"{status.LABELS[name]} {count}" for name, count in counts.items() if count)
    )
    print(f"Users: {', '.join(USERNAMES)}   Password: {PASSWORD}")
    print(f"Run it with:  REPAIR_TRACKER_INSTANCE={instance} flask --app repair_tracker run")


if __name__ == "__main__":
    main()
