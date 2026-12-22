"""Exceptions raised by quarchpy."""
import _thread
import re
import signal
import threading


class StreamError(Exception):
    """
    Raised when a stream ended because of a fault, rather than because the user stopped it.

    Attributes:
        device (str): ID of the module that failed.
        reason (str): Why the stream stopped, as given by QIS. For example "Overrun" or "Comms Failure".
        detail (str): Any further error text from QIS, or an empty string.
        frame_id (int): The invalid packet ID, or None if the fault was not a bad packet.
    """

    _BAD_PACKET = re.compile(r"Invalid Frame ID 0x([0-9A-F]{2})", re.IGNORECASE)

    def __init__(self, device, reason, detail=""):
        self.device = device
        self.reason = reason
        self.detail = detail
        match = self._BAD_PACKET.search(detail)
        self.frame_id = int(match.group(1), 16) if match else None

        super().__init__(f"Stream failed on {device}: {reason}" + (f". {detail}" if detail else ""))

    @classmethod
    def from_status(cls, device, status):
        """
        Creates an error from the full response to the QIS "stream?" command.

        Args:
            device (str): ID of the module.
            status (str): The full response, including every line.

        Returns:
            StreamError: The fault, or None if the stream is running or was stopped normally.
        """
        lines = [line.strip() for line in status.splitlines() if line.strip()]
        if not lines or not lines[0].lower().startswith("stopped"):
            return None
        reason = lines[0].partition(":")[2].strip()
        if reason.lower() in ("", "user"):
            return None

        # QIS puts the decode error on the first line, or on a later line starting with "Error"
        if reason.startswith("Error "):
            return cls(device, "Error", reason[len("Error "):].strip())
        detail = next((line[len("Error "):] for line in lines[1:] if line.startswith("Error ")), "")
        return cls(device, reason, detail)


class MainThreadRaiser:
    """
    Raises an exception in the main thread from a worker thread, interrupting whatever the script is doing.

    Python can only do this with a signal, so this borrows SIGINT (Ctrl+C), which still works as normal.
    Only the first exception is raised, so that a second one cannot interrupt the script's own clean up.
    """
    _lock = threading.Lock()
    _previous = None    # The normal Ctrl+C handler, while we are ready to raise
    _error = None

    @classmethod
    def arm(cls):
        """Gets ready to raise an exception. Does nothing if not called from the main thread."""
        with cls._lock:
            handler = signal.getsignal(signal.SIGINT)
            if cls._previous is None and callable(handler) and threading.current_thread() is threading.main_thread():
                cls._previous = handler
                signal.signal(signal.SIGINT, cls._handle_signal)

    @classmethod
    def throw(cls, error):
        """
        Raises the exception in the main thread.

        Returns:
            bool: False if it could not be raised, or if one has already been raised.
        """
        with cls._lock:
            if cls._previous is None or cls._error is not None:
                return False
            cls._error = error
        if hasattr(signal, "pthread_kill"):
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
        elif hasattr(signal, "raise_signal"):
            signal.raise_signal(signal.SIGINT)
        else:
            _thread.interrupt_main()    # Python 3.7 on Windows
        return True

    @classmethod
    def _handle_signal(cls, signum, frame):
        previous, error = cls._previous, cls._error
        if error is None:
            return previous(signum, frame)
        signal.signal(signal.SIGINT, previous)
        cls._previous = cls._error = None
        raise error
