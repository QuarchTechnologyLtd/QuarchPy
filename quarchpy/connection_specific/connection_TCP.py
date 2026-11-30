import time
import socket
import sys
import select

class TCPConn:
    def __init__(self, ConnTarget):
        #IP and port
        #9760 is the default address of modules -
        #In Qis do a '$list details' and it will show you ports
        TCP_PORT = 9760
        self.ConnTarget = ConnTarget
        #Creates connection socket
        self.Connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        #Sets buffer size
        self.BufferSize = 4096
        #Opens the connection
        self.Connection.connect((self.ConnTarget, TCP_PORT))

    def close(self):
        self.Connection.close()
        return True

    def send_raw_binary(self, data, expect_response=True):
        """Sends one binary frame over the network. Not written yet.

        Here so that a device can be asked whether its connection carries
        binary frames without the question being "is this USB?". Milestone 11
        fills it in; until then it says so plainly rather than letting a
        caller find out from an AttributeError.

        Three things make it more than the USB version with a socket swapped
        in, and none of them can be settled without a networked module:

        * TCP is a stream, so the reply is not delimited by the transfer the
          way a USB bulk packet is, and the read has to be driven by a length;
        * the frame size is a protocol constant here, not an endpoint
          property -- the C# uses 504 over TCP where USB uses 512;
        * text frames on this connection carry a two byte length prefix, and
          whether binary ones do has not been checked.
        """
        raise NotImplementedError(
            "Binary frames over TCP are not implemented yet. Connect to the "
            "module over USB, or see milestone 11.")

    def sendCommand(self, Command, readUntilCursor=True, expectedResponse=True):
        time.sleep(0.015)
        # Prepares the message to be sent
        MESSAGE_ready = (chr(len(Command + "\r\n")) + chr(0) + Command + "\r\n").encode()

        # Sends the message
        self.Connection.send(MESSAGE_ready)

        if expectedResponse == True:

            if sys.version_info >= (3, 0):  # Python3
                # Receives the raw response
                packet = self.Connection.recv(self.BufferSize)
                # the first two bytes are the size of the message
                messageLength = packet[0] + packet[1] * 256 # Its not used
                data = packet[2:]
                # the rest of the package is part of the message
                while (True):
                    if data.endswith(bytes("\r\n>", 'utf-8')):
                        break
                    else:
                        packet = self.Connection.recv(self.BufferSize)
                        data = data + packet[2:]
                data = data.decode()
                if data.endswith("\r\n>"):
                    data = data[:-3]
            else:  # python2
                # Receives raw the answer
                data_raw = self.Connection.recv(self.BufferSize)

                while (True):
                    if data_raw.endswith("\r\n>"):
                        break
                    else:
                        packet = self.Connection.recv(self.BufferSize)
                        data_raw = data_raw + packet[2:]

                # Decodes data and ignores the first character
                data = data_raw.decode("ISO-8859-1")[1:-3]

            return data
        else:
            return None

