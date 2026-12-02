"""Tests for closing a USB connection.

The case that matters is closing a connection to a module that has already
gone. Telling a module to enter its bootloader makes it reboot, so by the time
the connection is closed there may be nothing there to answer -- and the close
still has to let go of the interface.
"""

import pytest

from quarchpy.connection_specific.connection_USB import TQuarchUSB_IF


class FakeHandle:
    """Stands in for the libusb handle, counting what was released."""

    def __init__(self, write_error=None, read_error=None, reply=None,
                 release_error=None):
        self.write_error = write_error
        self.read_error = read_error
        self.reply = reply if reply is not None else bytearray([0, 0, 0x01, 0])
        self.release_error = release_error
        self.released = []

    def bulkWrite(self, endpoint, data, timeout):
        if self.write_error is not None:
            raise self.write_error
        return len(data)

    def bulkRead(self, endpoint, length, timeout):
        if self.read_error is not None:
            raise self.read_error
        return self.reply

    def releaseInterface(self, interface):
        if self.release_error is not None:
            raise self.release_error
        self.released.append(interface)


def _interface(packet_size=64, **kwargs):
    """An open USB interface. 64 bytes by default, which is the only size
    that sends an unlock on close."""
    interface = TQuarchUSB_IF(context=None)
    interface.deviceHandle = FakeHandle(**kwargs)
    interface.isOpen = 1
    interface.QCmdEP = 1
    interface.QCmdEPSize = packet_size
    return interface


def test_a_clean_close_releases_the_interface_and_reports_success():
    interface = _interface()
    handle = interface.deviceHandle

    assert interface.ClosePort() == 1
    assert handle.released == [interface.interface]
    assert interface.isOpen == 0


def test_the_interface_is_released_even_when_the_unlock_write_fails():
    """The module told to reboot is gone before the close.

    This used to return early, leaving the interface claimed for the life of
    the process -- so only unplugging the module freed it.
    """
    interface = _interface(write_error=IOError("no such device"))
    handle = interface.deviceHandle

    result = interface.ClosePort()

    assert handle.released == [interface.interface]
    assert result == 0, "the failure must still be reported"
    assert interface.lastError == 'Close: Unlock Write Fail'


def test_the_interface_is_released_even_when_the_unlock_reply_fails():
    interface = _interface(read_error=IOError("timeout"))
    handle = interface.deviceHandle

    assert interface.ClosePort() == 0
    assert handle.released == [interface.interface]


def test_a_failed_unlock_does_not_then_wait_for_a_reply():
    """There is nothing to read from a module that did not take the write."""
    interface = _interface(write_error=IOError("no such device"),
                           read_error=AssertionError("should not read"))

    interface.ClosePort()  # would raise AssertionError if it read


def test_the_handle_is_dropped_even_when_releasing_fails():
    """Otherwise the next caller sends on a handle that is already gone."""
    interface = _interface(release_error=IOError("already released"))

    assert interface.ClosePort() == 0
    assert interface.isOpen == 0
    assert interface.deviceHandle is None


def test_a_stale_error_is_not_reported_as_a_close_failure():
    """lastError carries whatever the previous command left behind."""
    interface = _interface()
    interface.lastError = 'Run: Read Error'

    assert interface.ClosePort() == 1


def test_a_pic32_is_not_sent_an_unlock():
    """quarchpy only locks and unlocks modules with a 64 byte endpoint, so a
    512 byte one must go straight to releasing the interface."""
    interface = _interface(packet_size=512,
                           write_error=AssertionError("should not write"))
    handle = interface.deviceHandle

    assert interface.ClosePort() == 1
    assert handle.released == [interface.interface]


def test_closing_a_port_that_was_never_open_is_reported():
    interface = TQuarchUSB_IF(context=None)

    assert interface.ClosePort() == 0
    assert interface.lastError == 'Close: Device Was Not Open'


def test_a_module_in_its_bootloader_is_not_sent_an_unlock():
    """It has no terminal to unlock, and would not answer if it had.

    The endpoint is 64 bytes, which is normally the size that gets the lock
    handshake. Being in the bootloader is what excludes it, not the size.
    """
    interface = _interface(packet_size=64,
                           write_error=AssertionError("should not write"))
    interface.in_bootloader_mode = True
    handle = interface.deviceHandle

    assert interface.ClosePort() == 1
    assert handle.released == [interface.interface]
