"""Application state, TCP chat, file transfer and command handling."""

import os
import socket
import threading
import time
import uuid

from . import protocol as P
from .console import Console
from .discovery import Discovery

CONNECT_TIMEOUT = 5.0
HANDSHAKE_TIMEOUT = 10.0
FILE_ACK_TIMEOUT = 60.0
CHUNK = 64 * 1024

HELP = """Commands:
  /list                    show online users
  /chat <name|number>      open a chat with a user
  <any text>               send a message to the current chat partner
  /send <file>             send a file to the current chat partner
  /leave                   close the current chat
  /status <online|away>    change your status
  /connect <ip> <port>     open a chat by address (when broadcast is blocked)
  /help                    show this help
  /quit                    exit"""


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


class Connection:
    """One TCP chat connection with a peer."""

    def __init__(self, sock, ip, name, port):
        self.sock = sock
        self.ip = ip
        self.name = name
        self.port = port                 # the peer's listening port
        self.send_lock = threading.Lock()
        self.closed = False

    @property
    def key(self):
        return (self.ip, self.port)

    def send(self, data):
        with self.send_lock:
            self.sock.sendall(data)

    def close(self, say_bye=False):
        if self.closed:
            return
        self.closed = True
        if say_bye:
            try:
                self.send(P.encode_frame(P.T_BYE))
            except OSError:
                pass
        P.shutdown_quietly(self.sock)


class App:
    def __init__(self, name, tcp_port, udp_port, bcast_addrs, downloads, color=True):
        self.name = name
        self.requested_port = tcp_port
        self.tcp_port = tcp_port
        self.status = "online"
        self.downloads = downloads
        self.instance_id = uuid.uuid4().hex[:8]
        self.console = Console(color=color)
        self.discovery = Discovery(self, udp_port, bcast_addrs, self.instance_id)

        # Shared state, protected by self.lock
        self.lock = threading.RLock()
        self.conns = {}          # (ip, port) -> Connection
        self.unread = {}         # (ip, port) -> [lines]
        self.current = None      # (ip, port) of the current chat partner
        self.last_list = []      # peers as shown by the last /list
        self.transfers = {}      # transfer id -> short progress text

        self.listen_sock = None
        self.running = threading.Event()

    # =============================================================== start ==

    def start(self):
        self._open_listener()
        self.discovery.open()
        self.running.set()
        threading.Thread(target=self._accept_loop, name="tcp-acceptor", daemon=True).start()
        self.discovery.start()
        c = self.console
        if self.tcp_port != self.requested_port:
            c.info("TCP port %d is busy, using %d instead" % (self.requested_port, self.tcp_port))
        c.info("Hello %s! Listening on TCP port %d" % (self.name, self.tcp_port))
        c.info("Broadcasting presence on UDP port %d (to %s)"
               % (self.discovery.udp_port, ", ".join(self.discovery.bcast_addrs)))
        c.info("Type /help for commands")

    def _open_listener(self):
        last_error = None
        for port in range(self.requested_port, self.requested_port + 20):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name != "nt":
                # On Windows SO_REUSEADDR would let two programs share the port.
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("", port))
                s.listen(16)
            except OSError as e:
                last_error = e
                s.close()
                continue
            s.settimeout(1.0)
            self.listen_sock = s
            self.tcp_port = port
            return
        raise OSError("no free TCP port from %d: %s" % (self.requested_port, last_error))

    # ============================================================ main loop ==

    def run(self):
        self.start()
        try:
            while self.running.is_set():
                line = self.console.read_line()
                if line is None:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    if line.startswith("/"):
                        if not self.handle_command(line):
                            break
                    else:
                        self.send_message(line)
                except Exception as e:     # a bad command must never kill the program
                    self.console.error("Unexpected error: %s" % e)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def shutdown(self):
        if not self.running.is_set():
            return
        self.running.clear()
        with self.lock:
            conns = list(self.conns.values())
            self.conns.clear()
        for conn in conns:
            conn.close(say_bye=True)
        self.discovery.stop()
        if self.listen_sock:
            try:
                self.listen_sock.close()
            except OSError:
                pass
        self.console.info("Bye!")
        self.console.close()

    # ============================================================= commands ==

    def handle_command(self, line):
        """Run one command. Returns False when the program should exit."""
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/quit" or cmd == "/exit":
            return False
        elif cmd == "/help":
            for row in HELP.splitlines():
                self.console.print(row)
        elif cmd == "/list":
            self.cmd_list()
        elif cmd == "/chat":
            self.cmd_chat(arg)
        elif cmd == "/send":
            self.cmd_send(arg)
        elif cmd == "/leave":
            self.cmd_leave()
        elif cmd == "/status":
            self.cmd_status(arg)
        elif cmd == "/connect":
            self.cmd_connect(arg)
        else:
            self.console.error("Unknown command %s. Type /help to see all commands." % cmd)
        return True

    def cmd_list(self):
        peers = self.discovery.snapshot()
        with self.lock:
            self.last_list = peers
            unread = {k: len(v) for k, v in self.unread.items()}
            current = self.current
        if not peers:
            self.console.info("No other users online yet")
            return
        width = max(len(p.name) for p in peers)
        for i, p in enumerate(peers, 1):
            extra = ""
            if p.key == current:
                extra += "  <- chatting"
            if unread.get(p.key):
                extra += "  (%d unread)" % unread[p.key]
            self.console.print("  %d. %-*s  (%s:%d)  %s%s"
                               % (i, width, p.name, p.ip, p.port, p.status, extra))

    def _find_target(self, arg):
        """Return (ip, port, name) for a number or a name, or None."""
        with self.lock:
            last_list = list(self.last_list)
            conns = list(self.conns.values())
        if arg.isdigit():
            peers = last_list or self.discovery.snapshot()
            idx = int(arg)
            if 1 <= idx <= len(peers):
                p = peers[idx - 1]
                return p.ip, p.port, p.name
            return None
        low = arg.lower()
        for p in self.discovery.snapshot():
            if p.name.lower() == low:
                return p.ip, p.port, p.name
        for c in conns:                    # someone who connected to us directly
            if c.name.lower() == low:
                return c.ip, c.port, c.name
        return None

    def cmd_chat(self, arg):
        if not arg:
            self.console.error("Usage: /chat <name|number>")
            return
        target = self._find_target(arg)
        if target is None:
            self.console.error("No online user '%s'. Use /list to see who is online." % arg)
            return
        self.open_chat(*target)

    def cmd_connect(self, arg):
        parts = arg.replace(":", " ").split()
        if len(parts) != 2 or not parts[1].isdigit():
            self.console.error("Usage: /connect <ip> <port>")
            return
        self.open_chat(parts[0], int(parts[1]), None)

    def open_chat(self, ip, port, name):
        key = (ip, port)
        with self.lock:
            conn = self.conns.get(key)
        fresh = conn is None
        if conn is None:
            label = name or "%s:%d" % key
            try:
                conn = self._connect(ip, port, P.KIND_CHAT)
            except OSError as e:
                self.console.error("Could not connect to %s (%s:%d): %s"
                                   % (label, ip, port, e))
                return
            conn = self._register(conn)
            threading.Thread(target=self._chat_receiver, args=(conn,),
                             name="tcp-receiver", daemon=True).start()
            self.console.info("Connected to %s (%s:%d)" % (conn.name, ip, port))
        with self.lock:
            self.current = key
            pending = self.unread.pop(key, [])
        if pending:
            self.console.info("Switched to %s - %d unread:" % (conn.name, len(pending)))
            for row in pending:
                self.console.print(row, "peer")
        elif not fresh:
            self.console.info("Switched to %s" % conn.name)

    def cmd_leave(self):
        with self.lock:
            key = self.current
            conn = self.conns.pop(key, None) if key else None
            self.current = None
        if key is None:
            self.console.error("You are not in a chat")
            return
        if conn:
            conn.close(say_bye=True)
            self.console.info("Left the chat with %s" % conn.name)

    def cmd_status(self, arg):
        arg = arg.lower()
        if arg not in ("online", "away"):
            self.console.error("Usage: /status <online|away>")
            return
        self.status = arg
        self.discovery.announce_now()
        self.console.info("Your status is now %s" % arg)

    # ================================================================= chat ==

    def send_message(self, text):
        with self.lock:
            key = self.current
            conn = self.conns.get(key) if key else None
        if conn is None:
            self.console.error("No open chat. Use /chat <name> first (or /help).")
            return
        if len(text.encode("utf-8")) > P.MAX_MESSAGE:
            self.console.error("Message too long (max %d KB). Send it as a file instead."
                               % (P.MAX_MESSAGE // 1024))
            return
        try:
            conn.send(P.encode_msg(text))
        except OSError as e:
            self.console.error("Message not sent, connection to %s lost: %s" % (conn.name, e))
            self._drop(conn, notify=False)
            return
        self.console.print("[%s] %s" % (self.name, text), "me")

    def _connect(self, ip, port, kind):
        sock = socket.create_connection((ip, port), timeout=CONNECT_TIMEOUT)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        sock.sendall(P.encode_frame(P.T_HELLO, self.name, self.tcp_port, kind))
        # The peer answers with its own HELLO so we learn its name.
        sock.settimeout(HANDSHAKE_TIMEOUT)
        reader = P.FrameReader(sock)
        try:
            ftype, args, _ = reader.read_frame()
        except (P.ConnectionClosed, P.ProtocolError):
            ftype, args = None, []
        if ftype != P.T_HELLO or len(args) < 3:
            P.shutdown_quietly(sock)
            raise OSError("peer did not answer the handshake")
        sock.settimeout(None)
        conn = Connection(sock, ip, args[0], port)
        conn.reader = reader
        return conn

    def _register(self, conn):
        """Store a chat connection; if one already exists, keep the old one
        for sending (the new one is still read until it closes)."""
        with self.lock:
            existing = self.conns.get(conn.key)
            if existing is None or existing.closed:
                self.conns[conn.key] = conn
        return conn

    def _chat_receiver(self, conn):
        reader = conn.reader
        try:
            while True:
                ftype, args, payload = reader.read_frame()
                if ftype == P.T_MSG:
                    self._deliver(conn, payload.decode("utf-8", errors="replace"))
                elif ftype == P.T_BYE:
                    self._drop(conn, notify=True, reason="left the chat")
                    return
                # unknown frame types are skipped (their payload is consumed)
        except (P.ConnectionClosed, ConnectionError):
            self._drop(conn, notify=True, reason="closed the connection")
        except P.ProtocolError as e:
            self._drop(conn, notify=True, reason="sent invalid data (%s)" % e)
        except OSError as e:
            self._drop(conn, notify=not conn.closed, reason="connection error: %s" % e)

    def _deliver(self, conn, text):
        line = "[%s] %s" % (conn.name, text)
        with self.lock:
            if self.current == conn.key:
                show = True
            else:
                show = False
                box = self.unread.setdefault(conn.key, [])
                box.append(line)
                count = len(box)
        if show:
            self.console.print(line, "peer")
        else:
            self.console.info("New message from %s (%d unread)" % (conn.name, count))

    def _drop(self, conn, notify, reason=""):
        was_closed = conn.closed
        conn.close()
        with self.lock:
            if self.conns.get(conn.key) is conn:
                del self.conns[conn.key]
                registered = True
            else:
                registered = False
            was_current = self.current == conn.key and registered
            if was_current:
                self.current = None
        if notify and registered and not was_closed and self.running.is_set():
            self.console.info("%s %s" % (conn.name, reason))
            if was_current:
                self.console.info("Chat closed. Use /list and /chat to start another one.")

    # ============================================================ incoming ==

    def _accept_loop(self):
        while self.running.is_set():
            try:
                sock, addr = self.listen_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_incoming, args=(sock, addr[0]),
                             name="tcp-receiver", daemon=True).start()

    def _handle_incoming(self, sock, ip):
        sock.settimeout(HANDSHAKE_TIMEOUT)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        reader = P.FrameReader(sock)
        try:
            ftype, args, _ = reader.read_frame()
            if ftype != P.T_HELLO or len(args) < 3 or not args[1].isdigit():
                raise P.ProtocolError("expected HELLO")
            name, port, kind = args[0], int(args[1]), args[2]
            sock.sendall(P.encode_frame(P.T_HELLO, self.name, self.tcp_port, kind))
        except (P.ProtocolError, P.ConnectionClosed, OSError):
            P.shutdown_quietly(sock)
            return

        if kind == P.KIND_FILE:
            self._receive_file(sock, reader, ip, name)
            return

        sock.settimeout(None)
        conn = Connection(sock, ip, name, port)
        conn.reader = reader
        self._register(conn)
        self.console.info("%s (%s:%d) opened a chat with you. Type /chat %s to reply."
                          % (name, ip, port, name))
        self._chat_receiver(conn)

    # ======================================================== file transfer ==

    def _set_transfer(self, tid, text):
        with self.lock:
            if text is None:
                self.transfers.pop(tid, None)
            else:
                self.transfers[tid] = text
            status = " ".join("[%s]" % t for t in self.transfers.values())
        self.console.set_status(status)

    def cmd_send(self, arg):
        path = arg.strip().strip('"').strip("'")
        if not path:
            self.console.error("Usage: /send <file>")
            return
        with self.lock:
            key = self.current
            conn = self.conns.get(key) if key else None
        if conn is None:
            self.console.error("No open chat. Use /chat <name> first.")
            return
        if not os.path.isfile(path):
            self.console.error("File not found: %s" % path)
            return
        threading.Thread(target=self._send_file, args=(conn.ip, conn.port, conn.name, path),
                         name="file-sender", daemon=True).start()

    def _send_file(self, ip, port, peer_name, path):
        filename = os.path.basename(path)
        tid = uuid.uuid4().hex
        try:
            size = os.path.getsize(path)
        except OSError as e:
            self.console.error("Cannot read %s: %s" % (path, e))
            return
        self.console.info("Sending %s (%s) to %s ..." % (filename, human_size(size), peer_name))
        start = time.monotonic()
        sock = None
        try:
            conn = self._connect(ip, port, P.KIND_FILE)
            sock = conn.sock
            sock.sendall(P.make_header(P.T_FILE, filename, length=size))
            sent = 0
            last_pct = -1
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(CHUNK)
                    if not chunk:
                        break
                    sock.sendall(chunk)
                    sent += len(chunk)
                    pct = sent * 100 // size if size else 100
                    if pct != last_pct:
                        last_pct = pct
                        self._set_transfer(tid, "send %s %d%%" % (filename, pct))
            if sent != size:
                raise OSError("file changed while sending")
            sock.settimeout(FILE_ACK_TIMEOUT)
            ftype, args, _ = conn.reader.read_frame()
            if ftype == P.T_FILE_ERR:
                raise OSError("receiver refused: %s" % (args[0] if args else "unknown error"))
            if ftype != P.T_FILE_OK:
                raise OSError("unexpected reply %s" % ftype)
            secs = max(time.monotonic() - start, 0.001)
            self.console.info("Sending %s (%s) ... 100%%  Done. (%.1f s, %s/s)"
                              % (filename, human_size(size), secs, human_size(size / secs)))
        except (OSError, P.ConnectionClosed, P.ProtocolError) as e:
            msg = str(e) or e.__class__.__name__
            if isinstance(e, P.ConnectionClosed):
                msg = "connection closed by %s" % peer_name
            self.console.error("Sending %s failed: %s" % (filename, msg))
        finally:
            self._set_transfer(tid, None)
            if sock is not None:
                P.shutdown_quietly(sock)

    @staticmethod
    def _display_path(p):
        try:
            rel = os.path.relpath(p)
        except ValueError:          # different drive on Windows
            return p
        return p if rel.startswith("..") else rel

    def _unique_path(self, filename):
        os.makedirs(self.downloads, exist_ok=True)
        base, ext = os.path.splitext(filename)
        candidate = os.path.join(self.downloads, filename)
        n = 1
        while os.path.exists(candidate) or os.path.exists(candidate + ".part"):
            candidate = os.path.join(self.downloads, "%s (%d)%s" % (base, n, ext))
            n += 1
        return candidate

    def _receive_file(self, sock, reader, ip, peer_name):
        tid = uuid.uuid4().hex
        part_path = None
        f = None
        try:
            sock.settimeout(60.0)
            ftype, args, size = reader.read_header()
            if ftype != P.T_FILE or not args:
                raise P.ProtocolError("expected FILE")
            filename = os.path.basename(args[0].replace("\\", "/")).strip() or "file"
            if filename in (".", ".."):
                filename = "file"
            with self.lock:                 # two transfers must not pick the same name
                final_path = self._unique_path(filename)
                part_path = final_path + ".part"
                f = open(part_path, "wb")
            self.console.info("Receiving %s (%s) from %s ..." % (filename, human_size(size), peer_name))
            got = 0
            last_pct = -1
            for chunk in reader.iter_payload(size):
                f.write(chunk)
                got += len(chunk)
                pct = got * 100 // size if size else 100
                if pct != last_pct:
                    last_pct = pct
                    self._set_transfer(tid, "recv %s %d%%" % (filename, pct))
            f.close()
            f = None
            os.replace(part_path, final_path)
            part_path = None
            sock.sendall(P.encode_frame(P.T_FILE_OK))
            self.console.info("Received %s from %s -> %s"
                              % (filename, peer_name, self._display_path(final_path)))
        except (P.ConnectionClosed, P.ProtocolError, OSError) as e:
            reason = "transfer interrupted" if isinstance(e, P.ConnectionClosed) else str(e)
            self.console.error("Receiving file from %s failed: %s" % (peer_name, reason))
            try:
                sock.sendall(P.encode_frame(P.T_FILE_ERR, reason[:100]))
            except OSError:
                pass
        finally:
            if f is not None:
                f.close()
            if part_path and os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
            self._set_transfer(tid, None)
            P.shutdown_quietly(sock)
