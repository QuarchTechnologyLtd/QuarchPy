"""Tests for sending a binary frame over USB.

These exercise TQuarchUSB_IF.send_raw_binary against a stand-in for the libusb
handle, so they need no module attached. What they are really protecting is
the difference from SendCommand(): bytes stay bytes, the frame is padded to
the endpoint's own size, and a failure is raised rather than returned.
"""

import pytest

from quarchpy.connection_specific.connection_USB import TQuarchUSB_IF


class FakeHandle:
    """Stands in for the libusb device handle.

    Records what was written and replays what was queued to be read, so a test
    can assert on the exact bytes that went out.
    """

    def __init__(self, reads=None, write_error=None, read_error=None):
        self.writes = []
        self.reads = list(reads or [])
        self.write_error = write_error
        self.read_error = read_error

    def bulkWrite(self, endpoint, data, timeout):
        if self.write_error is not None:
            raise self.write_error
        self.writes.append(data)
        return len(data)

    def bulkRead(self, endpoint, length, timeout):
        if self.read_error is not None:
            raise self.read_error
        return self.reads.pop(0)


def _interface(packet_size=64, **kwargs):
    """An open USB interface wired to a fake handle."""
    interface = TQuarchUSB_IF(context=None)
    interface.deviceHandle = FakeHandle(**kwargs)
    interface.isOpen = 1
    interface.QCmdEP = 1
    interface.QCmdEPSize = packet_size
    return interface


def test_a_high_byte_is_sent_as_one_byte():
    """The whole reason this exists.

    SendCommand() encodes as UTF-8, which turns 0x8D into c2 8d and makes the
    frame one byte longer than the device expects. This is the flash-mode key,
    which milestone 6 has to send intact.
    """
    interface = _interface()

    interface.send_raw_binary(bytes([0x8D, 0x7C, 0x6B, 0x5A]),
                            expect_response=False)

    written = interface.deviceHandle.writes[0]
    assert written[:4] == bytes([0x8D, 0x7C, 0x6B, 0x5A])


def test_the_frame_is_padded_to_the_endpoint_packet_size():
    """A PIC32 runs at 512, so a hardcoded 64 would be wrong for it."""
    interface = _interface(packet_size=512)

    interface.send_raw_binary(b"\x08", expect_response=False)

    written = interface.deviceHandle.writes[0]
    assert len(written) == 512
    assert written == b"\x08" + bytes(511)


def test_a_reply_comes_back_as_bytes():
    interface = _interface(reads=[bytearray([0x01, 0x00, 0x01, 0x00])])

    reply = interface.send_raw_binary(b"\x01")

    assert reply == bytes([0x01, 0x00, 0x01, 0x00])
    assert isinstance(reply, bytes)


def test_no_read_is_attempted_when_no_response_is_expected():
    """A command answered by resetting would otherwise cost a full timeout."""
    interface = _interface(read_error=AssertionError("should not read"))

    assert interface.send_raw_binary(b"\x08", expect_response=False) == b""


def test_a_string_is_refused():
    """Text goes through SendCommand. Accepting it here would reintroduce the
    encoding that this method exists to avoid."""
    interface = _interface()

    with pytest.raises(TypeError):
        interface.send_raw_binary("\x08")


def test_a_frame_larger_than_one_packet_is_refused():
    """Rather than silently truncating it."""
    interface = _interface(packet_size=64)

    with pytest.raises(ValueError):
        interface.send_raw_binary(bytes(65))


def test_sending_on_a_closed_port_raises():
    """SendCommand returns -1 here, which nothing checks."""
    interface = _interface()
    interface.isOpen = 0

    with pytest.raises(ConnectionError):
        interface.send_raw_binary(b"\x08")


def test_a_failed_write_raises():
    """The bug this replaces: a failed write returned -1, the caller carried
    on, and the following read returned a plausible empty answer."""
    interface = _interface(write_error=IOError("pipe error"))

    with pytest.raises(ConnectionError):
        interface.send_raw_binary(b"\x08")


def test_a_failed_read_raises():
    interface = _interface(read_error=IOError("timeout"))

    with pytest.raises(ConnectionError):
        interface.send_raw_binary(b"\x08")


class StubUSBConn:
    """Stands in for USBConn, recording the pass-through call."""

    def __init__(self):
        self.calls = []

    def send_raw_binary(self, data, expect_response=True):
        self.calls.append((data, expect_response))
        return b"reply"


class StubConnectionObj:
    def __init__(self, connection):
        self.connection = connection


def _device(connection):
    """A quarchDevice without opening anything.

    __init__ connects, so it is bypassed. This covers the one thing the tests
    above cannot: that send_binary reaches the connection by the right path.
    A typo there would only show up against hardware.
    """
    from quarchpy.device.device import quarchDevice

    device = object.__new__(quarchDevice)
    device.ConType = "PY"
    device.connectionObj = StubConnectionObj(connection)
    return device


def test_send_binary_passes_the_frame_through_unchanged():
    connection = StubUSBConn()

    reply = _device(connection).send_binary(b"\x08", expect_response=False)

    assert connection.calls == [(b"\x08", False)]
    assert reply == b"reply"


def test_send_binary_refuses_a_connection_that_cannot_carry_it():
    """A telnet or serial connection has no send_raw_binary, and should say so
    rather than fail with an AttributeError deeper down."""
    with pytest.raises(TypeError):
        _device(object()).send_binary(b"\x08")


def test_a_tcp_connection_is_asked_rather_than_assumed_to_be_unable():
    """The device does not know what USB is.

    TCPConn carries send_raw_binary so the question "does this connection take
    binary frames" has one answer for every connection type. It is not written
    yet, so it says that -- which is a different thing from "wrong connection",
    and the caller should be able to tell them apart.
    """
    from quarchpy.connection_specific.connection_TCP import TCPConn

    connection = object.__new__(TCPConn)

    with pytest.raises(NotImplementedError):
        _device(connection).send_binary(b"\x08")
