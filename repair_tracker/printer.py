"""Printing a label on the Nelko P21 over Bluetooth.

The P21 is a Bluetooth Classic serial device. The app connects to channel 1 of its address,
asks whether it is ready, sends one print job and disconnects. The commands are those the
community project merlinschumacher/nelko-p21-print documents (an unofficial source, since
Nelko publishes none). This is our own code, written from that description.

A job is a few text lines and then the picture. The print head is 96 dots (12 mm) wide and a
14 x 40 mm label is 320 dots long, so the picture is 96 wide and 320 high, 12 bytes a row,
with a 0 bit printing black. The label the app draws is 320 wide and 96 high, so it is turned
a quarter turn first. Which way up the text comes out does not matter on a plain rectangular
label, and the barcode reads either way.

Nothing here knows about the web. The connection is made by a function that can be swapped, so
the tests talk to a pretend printer.
"""

import contextlib
import errno
import fcntl
import re
import socket
import time
from collections.abc import Callable
from pathlib import Path

from PIL import Image

HEAD_DOTS = 96
LABEL_DOTS = 320
LABEL_MM = (14, 40)
GAP_MM = 5
CHANNEL = 1
DEFAULT_DENSITY = 10
MIN_DENSITY, MAX_DENSITY = 1, 15

CONNECT_TIMEOUT = 10  # seconds to reach a printer that may be asleep or out of range
REPLY_TIMEOUT = 4
LOCK_WAIT = 10
# After the job is sent, wait this long before closing, so the printer has taken all of it.
SETTLE_SECONDS = 1.0

ASK_STATUS = b"\x1b!?\r\n"
ASK_BATTERY = b"BATTERY?\r\n"
BATTERY_REPLY = len(b"BATTERY ") + 2 + len(b"\r\n")

_ADDRESS = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


class PrinterError(Exception):
    """The label could not be printed. The message is meant to be shown to the person."""


# The first byte the printer sends back for a status request. Zero means ready.
READY, LOW_BATTERY = 0x00, 0x30
STATUS_PROBLEMS = {
    0x01: "The printer lid is open. Close it and try again.",
    0x02: "The printer is busy feeding paper. Try again in a moment.",
    0x03: "The printer reports a paper error. Check the labels are loaded properly.",
    0x04: "The printer has no labels loaded. Load a roll and close the lid.",
    0x10: "The printer is paused.",
    0x20: "The printer is busy. Try again in a moment.",
    0x24: "The printer is out of labels.",
    0x80: "The printer is too hot. Let it cool down and try again.",
    0x90: "The printer has no power. Check its battery.",
}


# --- addresses and settings -----------------------------------------------------------


def parse_address(text: str) -> str:
    """A Bluetooth address such as 'aa:bb:cc:dd:ee:ff' or 'AA-BB-CC-DD-EE-FF', as 'AA:BB:...'."""
    cleaned = (text or "").strip().upper().replace("-", ":")
    if not _ADDRESS.match(cleaned):
        raise ValueError("A Bluetooth address looks like AA:BB:CC:DD:EE:FF.")
    return cleaned


def parse_density(text: str) -> int:
    try:
        value = int((text or "").strip())
    except ValueError:
        raise ValueError(
            f"Print darkness is a whole number from {MIN_DENSITY} to {MAX_DENSITY}."
        ) from None
    if not MIN_DENSITY <= value <= MAX_DENSITY:
        raise ValueError(f"Print darkness is a whole number from {MIN_DENSITY} to {MAX_DENSITY}.")
    return value


def supported() -> bool:
    """Whether this computer's Python can open a Bluetooth serial connection. It can on Linux,
    where the host is, and cannot on a Mac."""
    return hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM")


# --- the picture and the job ----------------------------------------------------------


def head_bitmap(label: Image.Image) -> bytes:
    """The label as the printer wants it: 96 wide, 320 high, 12 bytes a row, 0 bit = black."""
    if label.size != (LABEL_DOTS, HEAD_DOTS):
        raise PrinterError(
            f"The label is {label.width} x {label.height} dots and the printer needs "
            f"{LABEL_DOTS} x {HEAD_DOTS}."
        )
    turned = label.convert("1").rotate(90, expand=True)  # a quarter turn, anticlockwise
    # Pillow packs a 1-bit picture with the most significant bit first, a row to a whole
    # number of bytes, and 0 for black, which is the printer's format as it stands.
    data = turned.tobytes()
    if len(data) != (HEAD_DOTS // 8) * LABEL_DOTS:
        raise PrinterError("The label picture came out the wrong size.")
    return data


def build_job(bitmap: bytes, density: int = DEFAULT_DENSITY) -> bytes:
    if not MIN_DENSITY <= density <= MAX_DENSITY:
        raise ValueError("Print darkness is out of range.")
    head = (
        f"\r\nSIZE {LABEL_MM[0]} mm,{LABEL_MM[1]} mm\r\n"
        f"GAP {GAP_MM} mm,0 mm\r\n"
        "DIRECTION 1,1\r\n"
        f"DENSITY {density}\r\n"
        "CLS\r\n"
        f"BITMAP 0,0,{HEAD_DOTS // 8},{LABEL_DOTS},1,"
    ).encode("ascii")
    return head + bitmap + b"\r\nPRINT 1\r\n"


# --- talking to the printer -----------------------------------------------------------


def connect_rfcomm(address: str, timeout: float = CONNECT_TIMEOUT):
    """Open a serial connection to the printer. Raises PrinterError with a reason."""
    if not supported():
        raise PrinterError(
            "This computer cannot print over Bluetooth. Printing is done by the host."
        )
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    try:
        sock.settimeout(timeout)
        sock.connect((address, CHANNEL))
    except OSError as error:
        sock.close()
        raise PrinterError(_connection_problem(error)) from error
    return sock


def _connection_problem(error: OSError) -> str:
    if isinstance(error, TimeoutError) or error.errno == errno.ETIMEDOUT:
        reason = "It did not answer in time."
    elif error.errno in (errno.EACCES, errno.EPERM):
        reason = "The app is not allowed to use Bluetooth. Check the service settings."
    elif error.errno == errno.EAFNOSUPPORT:
        reason = "Bluetooth is not available on this host."
    elif error.errno in (errno.EHOSTDOWN, errno.EHOSTUNREACH, errno.ECONNREFUSED, errno.ECONNRESET):
        reason = "The printer refused or could not be found."
    else:
        reason = f"The connection failed ({error.strerror or error.errno})."
    return (
        f"Could not reach the printer. {reason} Check it is switched on and close by, and that "
        "it is not connected to the Nelko app on a phone."
    )


def _read(sock, count: int, timeout: float | None = None) -> bytes:
    """Read up to count bytes, waiting no longer than timeout in all. Fewer means it went quiet."""
    deadline = time.monotonic() + (REPLY_TIMEOUT if timeout is None else timeout)
    data = b""
    while len(data) < count:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(count - len(data))
        except TimeoutError:
            break
        except OSError as error:
            raise PrinterError("The printer stopped answering.") from error
        if not chunk:
            raise PrinterError("The printer closed the connection.")
        data += chunk
    return data


def _send(sock, data: bytes) -> None:
    try:
        sock.sendall(data)
    except OSError as error:
        raise PrinterError("The printer stopped answering.") from error


def ask_status(sock) -> int | None:
    """The printer's status byte, or None if it did not answer."""
    _send(sock, ASK_STATUS)
    reply = _read(sock, 1)
    return reply[0] if reply else None


def ask_battery(sock) -> tuple[int, bool] | None:
    """(percent, charging), or None if the printer did not give a usable answer."""
    _send(sock, ASK_BATTERY)
    reply = _read(sock, BATTERY_REPLY)
    if len(reply) != BATTERY_REPLY or not reply.startswith(b"BATTERY "):
        return None
    level, charging = reply[8], reply[9]
    tens, ones = level >> 4, level & 0x0F
    if tens > 9 or ones > 9:
        return None
    return tens * 10 + ones, bool(charging)


def explain_status(code: int | None) -> str | None:
    """Why the printer cannot print, or None if it can. No answer is not treated as a fault."""
    if code in (None, READY, LOW_BATTERY):
        return None
    return STATUS_PROBLEMS.get(
        code, f"The printer reported an unknown problem (code 0x{code:02X})."
    )


@contextlib.contextmanager
def one_at_a_time(lock_file: Path, wait: float = LOCK_WAIT):
    """Only one print at a time across all the app's workers, because the printer takes one
    connection. Raises PrinterError if another print does not finish in time."""
    Path(lock_file).parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_file, "a")  # noqa: SIM115 - kept open for as long as the lock is held
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise PrinterError(
                        "The printer is busy with another label. Try again in a moment."
                    ) from None
                time.sleep(0.1)
        yield
    finally:
        handle.close()  # closing the file releases the lock


def print_label(
    address: str,
    label: Image.Image,
    lock_file: Path,
    density: int = DEFAULT_DENSITY,
    connect: Callable | None = None,
) -> None:
    """Print one label. Raises PrinterError, with a message to show, if it cannot."""
    job = build_job(head_bitmap(label), density)
    with one_at_a_time(lock_file):
        sock = (connect or connect_rfcomm)(address)
        try:
            problem = explain_status(ask_status(sock))
            if problem:
                raise PrinterError(problem)
            try:
                sock.sendall(job)
            except OSError as error:
                raise PrinterError(
                    "The printer stopped answering while the label was sent."
                ) from error
            time.sleep(SETTLE_SECONDS)
        finally:
            sock.close()


def check_printer(address: str, lock_file: Path, connect: Callable | None = None) -> dict:
    """Ask the printer how it is, without printing. Returns {'problem', 'battery', 'charging'}.

    'problem' is None if it is ready. Raises PrinterError if it cannot be reached.
    """
    with one_at_a_time(lock_file):
        sock = (connect or connect_rfcomm)(address)
        try:
            problem = explain_status(ask_status(sock))
            battery = ask_battery(sock)
        finally:
            sock.close()
    return {
        "problem": problem,
        "battery": battery[0] if battery else None,
        "charging": battery[1] if battery else None,
    }
