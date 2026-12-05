"""Peer discovery and online status over UDP broadcast."""

import socket
import threading
import time

from . import protocol

BROADCAST_INTERVAL = 3.0
PEER_TIMEOUT = 10.0


class Peer:
    __slots__ = ("name", "ip", "port", "status", "id", "last_seen")

    def __init__(self, name, ip, port, status, pid):
        self.name = name
        self.ip = ip
        self.port = port
        self.status = status
        self.id = pid
        self.last_seen = time.monotonic()

    @property
    def key(self):
        return (self.ip, self.port)


class Discovery:
    """Owns the broadcaster thread and the listener thread.

    `peers` maps instance_id -> Peer and is shared with the main thread, so
    every access goes through `self.lock`.
    """

    def __init__(self, app, udp_port, bcast_addrs, instance_id):
        self.app = app
        self.udp_port = udp_port
        self.bcast_addrs = list(bcast_addrs)
        self.instance_id = instance_id
        self.peers = {}
        self.lock = threading.Lock()
        self.running = threading.Event()
        self.recv_sock = None
        self.send_sock = None
        self.wakeup = threading.Event()

    # ----------------------------------------------------------- sockets --

    def open(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Several programs on one machine must be able to bind the same
        # UDP port, so the address-reuse options are set before bind().
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("", self.udp_port))
        s.settimeout(1.0)
        self.recv_sock = s

        t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        t.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.send_sock = t

    def start(self):
        self.running.set()
        threading.Thread(target=self._broadcast_loop, name="udp-broadcaster",
                         daemon=True).start()
        threading.Thread(target=self._listen_loop, name="udp-listener",
                         daemon=True).start()

    def stop(self):
        self.running.clear()
        self.wakeup.set()
        try:
            app = self.app
            self._send(protocol.encode_udp_bye(app.name, app.tcp_port, self.instance_id))
        except OSError:
            pass
        for s in (self.recv_sock, self.send_sock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def _send(self, data):
        """Send to every broadcast address; fail only if all of them fail."""
        errors = []
        for addr in self.bcast_addrs:
            try:
                self.send_sock.sendto(data, (addr, self.udp_port))
            except OSError as e:
                errors.append(e)
        if errors and len(errors) == len(self.bcast_addrs):
            raise errors[0]

    # ----------------------------------------------------------- threads --

    def announce_now(self):
        """Ask the broadcaster to send immediately (used after /status)."""
        self.wakeup.set()

    def _broadcast_loop(self):
        failing = False
        while self.running.is_set():
            app = self.app
            msg = protocol.encode_hello(app.name, app.tcp_port, app.status, self.instance_id)
            try:
                self._send(msg)
                failing = False
            except OSError as e:
                if not failing:                 # report once, not every 3 s
                    app.console.error("UDP broadcast failed: %s" % e)
                failing = True
            self.wakeup.wait(BROADCAST_INTERVAL)
            self.wakeup.clear()

    def _listen_loop(self):
        while self.running.is_set():
            try:
                data, addr = self.recv_sock.recvfrom(2048)
            except socket.timeout:
                data = None
            except OSError:
                if not self.running.is_set():
                    break
                continue
            if data:
                self._handle(data, addr[0])
            self._expire()

    # ----------------------------------------------------------- updates --

    def _handle(self, data, ip):
        msg = protocol.decode_udp(data)
        if msg is None or msg["id"] == self.instance_id:
            return
        console = self.app.console
        if msg["type"] == protocol.UDP_BYE:
            with self.lock:
                peer = self.peers.pop(msg["id"], None)
            if peer:
                console.info("%s went offline" % peer.name)
            return

        with self.lock:
            peer = self.peers.get(msg["id"])
            if peer is None:
                peer = Peer(msg["name"], ip, msg["port"], msg["status"], msg["id"])
                self.peers[msg["id"]] = peer
                event = "new"
            else:
                event = "status" if peer.status != msg["status"] else None
                peer.status = msg["status"]
                peer.name = msg["name"]
                peer.ip = ip
                peer.port = msg["port"]
                peer.last_seen = time.monotonic()
        if event == "new":
            console.info("%s is online (%s:%d, %s)" % (peer.name, ip, peer.port, peer.status))
        elif event == "status":
            console.info("%s is now %s" % (peer.name, peer.status))

    def _expire(self):
        now = time.monotonic()
        with self.lock:
            gone = [p for p in self.peers.values() if now - p.last_seen > PEER_TIMEOUT]
            for p in gone:
                del self.peers[p.id]
        for p in gone:
            self.app.console.info("%s went offline (no broadcast for %ds)"
                                  % (p.name, PEER_TIMEOUT))

    # ----------------------------------------------------------- queries --

    def snapshot(self):
        """Sorted copy of the online list, safe to use without the lock."""
        with self.lock:
            peers = list(self.peers.values())
        peers.sort(key=lambda p: (p.name.lower(), p.ip, p.port))
        return peers
