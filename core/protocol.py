"""Wire formats used by LAN Chat.

UDP (discovery, one datagram per message, UTF-8 text):

    HELLO|<name>|<tcp_port>|<status>|<instance_id>
    BYE|<name>|<tcp_port>|<instance_id>

TCP (chat and file transfer). TCP is a byte stream, so every frame starts
with a one-line header that ends with '\\n'. The last header field is always
the length of the payload that follows the newline:

    <TYPE>|<arg1>|...|<argN>|<payload_length>\\n<payload bytes>

    HELLO|<name>|<tcp_port>|<kind>|0      first frame on every connection,
                                          kind is "chat" or "file"
    MSG|<n>                               n bytes of UTF-8 text
    FILE|<filename>|<n>                   n bytes of raw file content
    FILE_OK|0                             receiver saved the file
    FILE_ERR|<reason>|0                   receiver could not save the file
    BYE|0                                 sender is closing the chat
"""

import re
import socket

UDP_HELLO = "HELLO"
UDP_BYE = "BYE"

T_HELLO = "HELLO"
T_MSG = "MSG"
T_FILE = "FILE"
T_FILE_OK = "FILE_OK"
T_FILE_ERR = "FILE_ERR"
T_BYE = "BYE"

KIND_CHAT = "chat"
KIND_FILE = "file"

MAX_HEADER = 1024
MAX_MESSAGE = 64 * 1024
SEP = "|"

_NAME_RE = re.compile(r"^[^\s|]{1,32}$")


class ProtocolError(Exception):
    """The peer sent something that does not follow the protocol."""


class ConnectionClosed(Exception):
    """The peer closed the connection (possibly in the middle of a frame)."""


def valid_name(name):
    return bool(_NAME_RE.match(name))


def clean_field(value):
    """Make a value safe to place inside a header field."""
    return value.replace(SEP, "_").replace("\n", " ").replace("\r", " ")


# ---------------------------------------------------------------- UDP ----

def encode_hello(name, tcp_port, status, instance_id):
    return SEP.join([UDP_HELLO, name, str(tcp_port), status, instance_id]).encode("utf-8")


def encode_udp_bye(name, tcp_port, instance_id):
    return SEP.join([UDP_BYE, name, str(tcp_port), instance_id]).encode("utf-8")


def decode_udp(data):
    """Return a dict describing the datagram, or None if it is not ours."""
    try:
        parts = data.decode("utf-8").strip().split(SEP)
    except UnicodeDecodeError:
        return None
    try:
        if parts[0] == UDP_HELLO and len(parts) == 5:
            status = parts[3] if parts[3] in ("online", "away") else "online"
            return {"type": UDP_HELLO, "name": parts[1], "port": int(parts[2]),
                    "status": status, "id": parts[4]}
        if parts[0] == UDP_BYE and len(parts) == 4:
            return {"type": UDP_BYE, "name": parts[1], "port": int(parts[2]),
                    "id": parts[3]}
    except ValueError:
        return None
    return None


# ---------------------------------------------------------------- TCP ----

def make_header(ftype, *args, length=0):
    fields = [ftype] + [clean_field(str(a)) for a in args] + [str(length)]
    return (SEP.join(fields) + "\n").encode("utf-8")


def encode_frame(ftype, *args, payload=b""):
    return make_header(ftype, *args, length=len(payload)) + payload


def encode_msg(text):
    return encode_frame(T_MSG, payload=text.encode("utf-8"))


class FrameReader:
    """Reads framed messages from a TCP socket.

    recv() may return any number of bytes, so everything goes through an
    internal buffer: a header is complete only when '\\n' arrives, and a
    payload is complete only when exactly <length> bytes have been read.
    """

    def __init__(self, sock, bufsize=65536):
        self.sock = sock
        self.bufsize = bufsize
        self.buf = bytearray()

    def _fill(self):
        chunk = self.sock.recv(self.bufsize)
        if not chunk:
            raise ConnectionClosed()
        self.buf.extend(chunk)

    def read_header(self):
        """Return (type, args, payload_length)."""
        while True:
            idx = self.buf.find(b"\n")
            if idx >= 0:
                break
            if len(self.buf) > MAX_HEADER:
                raise ProtocolError("header too long")
            self._fill()
        line = bytes(self.buf[:idx])
        del self.buf[:idx + 1]
        try:
            fields = line.decode("utf-8").split(SEP)
            length = int(fields[-1])
        except (UnicodeDecodeError, ValueError):
            raise ProtocolError("bad header: %r" % line[:80])
        if length < 0 or len(fields) < 2:
            raise ProtocolError("bad header: %r" % line[:80])
        return fields[0], fields[1:-1], length

    def read_exact(self, n):
        """Read exactly n bytes (loops on recv until they all arrive)."""
        while len(self.buf) < n:
            self._fill()
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data

    def iter_payload(self, n, chunk=65536):
        """Yield the payload in pieces, so large files never sit in memory."""
        remaining = n
        if self.buf:
            take = min(len(self.buf), remaining)
            yield bytes(self.buf[:take])
            del self.buf[:take]
            remaining -= take
        while remaining > 0:
            data = self.sock.recv(min(chunk, remaining))
            if not data:
                raise ConnectionClosed()
            remaining -= len(data)
            yield data

    def read_frame(self, max_payload=MAX_MESSAGE):
        ftype, args, length = self.read_header()
        if length > max_payload:
            raise ProtocolError("payload too large (%d bytes)" % length)
        return ftype, args, self.read_exact(length)


def send_all(sock, data):
    sock.sendall(data)


def shutdown_quietly(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
