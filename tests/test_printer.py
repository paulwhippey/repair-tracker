"""Printing a label over Bluetooth, tested against a pretend printer.

The real printer cannot be used by a test, so `FakePrinter` stands in for it at the other end of
a connected pair of sockets. It answers the way the printer is documented to, and keeps every
byte it was sent, so a test can check exactly what the app would put on the air.
"""

import errno
import socket
import threading
import time

import pytest
from PIL import Image

from repair_tracker import labels, printer
from repair_tracker.printer import PrinterError


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(printer, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(printer, "REPLY_TIMEOUT", 0.3)


class FakePrinter:
    """The printer's end of the connection."""

    def __init__(self, status=b"\x00", battery=b"BATTERY \x87\x00\r\n", answer=True, delay=0.0):
        self.client, self.server = socket.socketpair()
        self.status, self.battery = status, battery
        self.answer, self.delay = answer, delay
        self.log = []  # what was received, in order: ("status",), ("battery",), ("job", bytes)
        self.addresses = []
        self.closed = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        buffer = b""
        while True:
            try:
                chunk = self.server.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk
            while buffer:
                if buffer.startswith(printer.ASK_STATUS):
                    buffer = buffer[len(printer.ASK_STATUS) :]
                    self.log.append(("status",))
                    self._reply(self.status)
                elif buffer.startswith(printer.ASK_BATTERY):
                    buffer = buffer[len(printer.ASK_BATTERY) :]
                    self.log.append(("battery",))
                    self._reply(self.battery)
                elif buffer.endswith(b"PRINT 1\r\n"):
                    self.log.append(("job", buffer))
                    buffer = b""
                else:
                    break  # a job still arriving
        self.closed.set()

    def _reply(self, data):
        if not self.answer or not data:
            return
        if self.delay:
            time.sleep(self.delay)
        self.server.sendall(data)

    def connect(self, address, timeout=None):
        self.addresses.append(address)
        return self.client

    @property
    def jobs(self):
        return [entry[1] for entry in self.log if entry[0] == "job"]

    def wait_closed(self):
        assert self.closed.wait(2), "the connection was never closed"


def a_label(text="202612010001"):
    return labels.render(text, text)


def lock(tmp_path):
    return tmp_path / "printer.lock"


# --- addresses and settings -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [("aa:bb:cc:dd:ee:ff", "AA:BB:CC:DD:EE:FF"), (" AA:BB:CC:DD:EE:FF ", "AA:BB:CC:DD:EE:FF"),
     ("aa-bb-cc-dd-ee-ff", "AA:BB:CC:DD:EE:FF"), ("00:11:22:33:44:55", "00:11:22:33:44:55")],
)  # fmt: skip
def test_good_addresses_are_tidied(text, expected):
    assert printer.parse_address(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:FF:00", "GG:BB:CC:DD:EE:FF", "AABBCCDDEEFF",
     "AA:BB:CC:DD:EE:F", "AA:BB:CC:DD:EE:FFF", "../../etc/passwd", "AA:BB:CC:DD:EE:FF; rm -rf /"],
)  # fmt: skip
def test_bad_addresses_are_refused(text):
    with pytest.raises(ValueError, match="Bluetooth address"):
        printer.parse_address(text)


@pytest.mark.parametrize(("text", "value"), [("1", 1), ("10", 10), (" 15 ", 15)])
def test_good_darkness(text, value):
    assert printer.parse_density(text) == value


@pytest.mark.parametrize("text", ["0", "16", "-1", "", "abc", "1.5", "10 11"])
def test_bad_darkness_is_refused(text):
    with pytest.raises(ValueError, match="whole number from 1 to 15"):
        printer.parse_density(text)


def test_support_depends_on_the_computer_having_bluetooth_sockets(monkeypatch):
    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    assert printer.supported() is True
    monkeypatch.delattr(socket, "BTPROTO_RFCOMM")
    assert printer.supported() is False
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.delattr(socket, "AF_BLUETOOTH")
    assert printer.supported() is False


# --- the picture the printer is sent --------------------------------------------------


def only_black_dot_at(x, y):
    image = Image.new("1", (320, 96), 1)
    image.putpixel((x, y), 0)
    return image


def black_bits(data):
    """(row, column) of every black dot in the printer's 12-bytes-a-row picture."""
    return [
        (index // 12, (index % 12) * 8 + bit)
        for index, byte in enumerate(data)
        for bit in range(8)
        if not byte & (0x80 >> bit)
    ]


def test_the_picture_is_12_bytes_a_row_and_320_rows():
    assert len(printer.head_bitmap(a_label())) == 12 * 320 == 3840


def test_a_white_label_is_all_ones_and_a_black_one_all_zeros():
    assert printer.head_bitmap(Image.new("1", (320, 96), 1)) == b"\xff" * 3840
    assert printer.head_bitmap(Image.new("1", (320, 96), 0)) == b"\x00" * 3840


@pytest.mark.parametrize(
    ("x", "y", "row", "column"),
    [(0, 0, 319, 0), (319, 0, 0, 0), (0, 95, 319, 95), (319, 95, 0, 95), (100, 40, 219, 40)],
)
def test_a_black_dot_lands_where_the_quarter_turn_puts_it(x, y, row, column):
    # Turned anticlockwise: the label's top left is the bottom left of the picture the
    # printer is sent, and its right-hand end is the printer's first row.
    assert black_bits(printer.head_bitmap(only_black_dot_at(x, y))) == [(row, column)]


def test_only_the_bit_that_should_be_clear_is_clear_in_the_byte():
    data = printer.head_bitmap(only_black_dot_at(0, 7))  # column 7 is the last bit of byte 0
    assert data[319 * 12] == 0b11111110
    assert data[319 * 12 + 1 :] == b"\xff" * 11 + data[319 * 12 + 12 :]


def test_the_picture_is_the_label_turned_with_nothing_lost_or_mirrored():
    label = a_label("C-0007")
    data = printer.head_bitmap(label)
    back = Image.frombytes("1", (96, 320), data).rotate(-90, expand=True)
    assert back.tobytes() == label.tobytes()


def test_a_label_of_the_wrong_size_is_refused():
    with pytest.raises(PrinterError, match="320 x 96"):
        printer.head_bitmap(Image.new("1", (400, 96), 1))
    with pytest.raises(PrinterError):
        printer.head_bitmap(Image.new("1", (96, 320), 1))


def test_the_label_may_be_in_any_picture_mode():
    assert printer.head_bitmap(Image.new("L", (320, 96), 255)) == b"\xff" * 3840
    assert printer.head_bitmap(Image.new("RGB", (320, 96), (0, 0, 0))) == b"\x00" * 3840


def test_the_job_is_the_documented_sequence_of_commands():
    bitmap = b"\xaa" * 3840
    job = printer.build_job(bitmap, 7)
    assert job == (
        b"\r\nSIZE 14 mm,40 mm\r\nGAP 5 mm,0 mm\r\nDIRECTION 1,1\r\nDENSITY 7\r\nCLS\r\n"
        b"BITMAP 0,0,12,320,1," + bitmap + b"\r\nPRINT 1\r\n"
    )


@pytest.mark.parametrize("density", [0, 16, -3])
def test_a_darkness_out_of_range_is_refused(density):
    with pytest.raises(ValueError):
        printer.build_job(b"\x00" * 3840, density)


# --- printing -------------------------------------------------------------------------


def test_a_label_is_sent_after_asking_whether_the_printer_is_ready(tmp_path):
    fake = FakePrinter()
    label = a_label()
    printer.print_label("AA:BB:CC:DD:EE:FF", label, lock(tmp_path), 9, connect=fake.connect)
    fake.wait_closed()
    assert fake.addresses == ["AA:BB:CC:DD:EE:FF"]
    assert [entry[0] for entry in fake.log] == ["status", "job"]
    assert fake.jobs == [printer.build_job(printer.head_bitmap(label), 9)]


def test_the_connection_is_closed_afterwards_even_when_it_goes_wrong(tmp_path):
    fake = FakePrinter(status=b"\x01")
    with pytest.raises(PrinterError):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    fake.wait_closed()


def test_the_default_darkness_is_used_when_none_is_given(tmp_path):
    fake = FakePrinter()
    printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    fake.wait_closed()
    assert f"DENSITY {printer.DEFAULT_DENSITY}\r\n".encode() in fake.jobs[0]


@pytest.mark.parametrize(
    ("code", "words"),
    [(0x01, "lid is open"), (0x02, "feeding"), (0x03, "paper error"), (0x04, "no labels"),
     (0x10, "paused"), (0x20, "busy"), (0x24, "out of labels"), (0x80, "too hot"),
     (0x90, "no power")],
)  # fmt: skip
def test_a_printer_that_is_not_ready_says_why_and_is_sent_no_label(tmp_path, code, words):
    fake = FakePrinter(status=bytes([code]))
    with pytest.raises(PrinterError, match=words):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    fake.wait_closed()
    assert fake.jobs == [] and fake.log == [("status",)]


def test_every_documented_problem_has_a_message():
    for code, message in printer.STATUS_PROBLEMS.items():
        assert printer.explain_status(code) == message and message.endswith(".")


def test_an_unknown_status_is_reported_with_its_code(tmp_path):
    fake = FakePrinter(status=b"\x77")
    with pytest.raises(PrinterError, match="unknown problem .code 0x77"):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    assert fake.jobs == []


@pytest.mark.parametrize("code", [0x00, 0x30])
def test_ready_and_low_battery_both_print(tmp_path, code):
    fake = FakePrinter(status=bytes([code]))
    printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    fake.wait_closed()
    assert len(fake.jobs) == 1


def test_a_printer_that_does_not_answer_the_status_question_is_still_sent_the_label(tmp_path):
    fake = FakePrinter(answer=False)
    start = time.monotonic()
    printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)
    fake.wait_closed()
    assert len(fake.jobs) == 1
    assert time.monotonic() - start < 2


def test_a_slow_answer_is_waited_for(tmp_path):
    fake = FakePrinter(status=b"\x01", delay=0.1)
    with pytest.raises(PrinterError, match="lid is open"):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)


def test_the_printer_hanging_up_is_reported(tmp_path):
    fake = FakePrinter()
    fake.server.close()
    with pytest.raises(PrinterError, match="closed the connection|stopped answering"):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=fake.connect)


class BrokenOnSend:
    """Accepts the status question and then fails when the label is sent."""

    def __init__(self):
        self.closed = False

    def sendall(self, data):
        if data != printer.ASK_STATUS:
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    def settimeout(self, value):
        pass

    def recv(self, count):
        return b"\x00"

    def close(self):
        self.closed = True


def test_a_connection_lost_while_sending_is_reported_and_closed(tmp_path):
    sock = BrokenOnSend()
    with pytest.raises(PrinterError, match="stopped answering while the label was sent"):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=lambda a: sock)
    assert sock.closed


def test_the_wrong_size_label_never_opens_a_connection(tmp_path):
    calls = []
    with pytest.raises(PrinterError):
        printer.print_label(
            "AA:BB:CC:DD:EE:FF", Image.new("1", (10, 10)), lock(tmp_path), connect=calls.append
        )
    assert calls == []


# --- reaching the printer -------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (TimeoutError(), "did not answer in time"),
        (OSError(errno.ETIMEDOUT, "timed out"), "did not answer in time"),
        (OSError(errno.EACCES, "denied"), "not allowed to use Bluetooth"),
        (OSError(errno.EPERM, "denied"), "not allowed to use Bluetooth"),
        (OSError(errno.EAFNOSUPPORT, "x"), "Bluetooth is not available"),
        (OSError(errno.EHOSTDOWN, "down"), "refused or could not be found"),
        (OSError(errno.ECONNREFUSED, "no"), "refused or could not be found"),
        (OSError(errno.ENOENT, "odd"), "connection failed"),
    ],
)
def test_each_way_of_not_reaching_the_printer_has_a_helpful_message(error, words):
    message = printer._connection_problem(error)
    assert words in message
    assert "switched on and close by" in message and "Nelko app on a phone" in message


class RecordingSocket:
    instances = []

    def __init__(self, family, kind, protocol):
        self.args, self.timeout, self.connected, self.closed = (
            (family, kind, protocol),
            None,
            None,
            False,
        )
        self.fail = None
        RecordingSocket.instances.append(self)

    def settimeout(self, value):
        self.timeout = value

    def connect(self, target):
        if RecordingSocket.error:
            raise RecordingSocket.error
        self.connected = target

    def close(self):
        self.closed = True


@pytest.fixture
def bluetooth(monkeypatch):
    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.setattr(socket, "socket", RecordingSocket)
    RecordingSocket.instances, RecordingSocket.error = [], None
    return RecordingSocket


def test_the_real_connection_is_a_serial_socket_to_channel_1(bluetooth):
    sock = printer.connect_rfcomm("AA:BB:CC:DD:EE:FF")
    assert sock.args == (31, socket.SOCK_STREAM, 3)
    assert sock.connected == ("AA:BB:CC:DD:EE:FF", 1)
    assert sock.timeout == printer.CONNECT_TIMEOUT
    assert not sock.closed


def test_a_failed_connection_is_closed_and_explained(bluetooth):
    bluetooth.error = OSError(errno.EHOSTDOWN, "down")
    with pytest.raises(PrinterError, match="Could not reach the printer"):
        printer.connect_rfcomm("AA:BB:CC:DD:EE:FF")
    assert bluetooth.instances[0].closed


def test_a_computer_without_bluetooth_sockets_says_so(monkeypatch):
    monkeypatch.delattr(socket, "AF_BLUETOOTH", raising=False)
    with pytest.raises(PrinterError, match="cannot print over Bluetooth"):
        printer.connect_rfcomm("AA:BB:CC:DD:EE:FF")


# --- one at a time --------------------------------------------------------------------


def test_a_second_print_waits_and_then_gives_up_politely(tmp_path):
    with printer.one_at_a_time(lock(tmp_path)):
        with pytest.raises(PrinterError, match="busy with another label"):
            with printer.one_at_a_time(lock(tmp_path), wait=0.3):
                pytest.fail("got the lock while it was held")


def test_the_lock_is_given_up_afterwards_and_after_an_error(tmp_path):
    with printer.one_at_a_time(lock(tmp_path)):
        pass
    with pytest.raises(RuntimeError):
        with printer.one_at_a_time(lock(tmp_path)):
            raise RuntimeError("boom")
    with printer.one_at_a_time(lock(tmp_path), wait=0.3):
        pass


def test_a_print_that_fails_does_not_leave_the_printer_locked(tmp_path):
    bad = FakePrinter(status=b"\x04")
    with pytest.raises(PrinterError):
        printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=bad.connect)
    good = FakePrinter()
    printer.print_label("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path), connect=good.connect)
    good.wait_closed()
    assert len(good.jobs) == 1


def test_two_prints_at_once_go_one_after_the_other(tmp_path):
    order = []

    def slow_connect(address):
        order.append("connect")
        time.sleep(0.2)
        fake = FakePrinter()
        fakes.append(fake)
        return fake.client

    fakes = []
    threads = [
        threading.Thread(
            target=printer.print_label,
            args=("AA:BB:CC:DD:EE:FF", a_label(), lock(tmp_path)),
            kwargs={"connect": slow_connect},
        )
        for _ in range(2)
    ]
    start = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(fakes) == 2 and all(len(f.jobs) == 1 for f in fakes)
    assert time.monotonic() - start >= 0.4  # the second waited for the first


# --- checking the printer -------------------------------------------------------------


def test_checking_reports_ready_and_the_battery_without_printing(tmp_path):
    fake = FakePrinter(battery=b"BATTERY \x87\x00\r\n")
    result = printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=fake.connect)
    fake.wait_closed()
    assert result == {"problem": None, "battery": 87, "charging": False}
    assert fake.jobs == [] and [e[0] for e in fake.log] == ["status", "battery"]


def test_checking_shows_when_it_is_charging(tmp_path):
    fake = FakePrinter(battery=b"BATTERY \x99\x01\r\n")
    result = printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=fake.connect)
    assert result["battery"] == 99 and result["charging"] is True


@pytest.mark.parametrize("reply", [b"", b"BATTERY \xff\x00\r\n", b"BATTERY \x1a\x00\r\n", b"NOPE"])
def test_a_battery_answer_that_makes_no_sense_is_left_out(tmp_path, reply):
    fake = FakePrinter(battery=reply, answer=bool(reply))
    result = printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=fake.connect)
    assert result["battery"] is None and result["charging"] is None


def test_a_battery_answer_arriving_in_pieces_is_put_together(tmp_path):
    fake = FakePrinter()

    def in_pieces(data):
        if data == fake.battery:
            for piece in (b"BATT", b"ERY ", b"\x42", b"\x00\r", b"\n"):
                fake.server.sendall(piece)
                time.sleep(0.02)
        else:
            fake.server.sendall(data)

    fake._reply = in_pieces
    result = printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=fake.connect)
    assert result["battery"] == 42


def test_checking_reports_a_problem_but_still_gives_the_battery(tmp_path):
    fake = FakePrinter(status=b"\x01")
    result = printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=fake.connect)
    assert "lid is open" in result["problem"] and result["battery"] == 87


def test_checking_a_printer_that_cannot_be_reached_raises(tmp_path):
    def refuse(address):
        raise PrinterError("Could not reach the printer. It did not answer in time.")

    with pytest.raises(PrinterError, match="Could not reach"):
        printer.check_printer("AA:BB:CC:DD:EE:FF", lock(tmp_path), connect=refuse)
