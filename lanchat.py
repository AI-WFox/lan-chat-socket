#!/usr/bin/env python3
"""LAN Chat & File Sharing (command line).

Usage examples:
    python lanchat.py --name Quan
    python lanchat.py --name Minh --port 5001
    python lanchat.py --name Lan --local          # several instances, one PC
    python lanchat.py --name Huy --bcast 192.168.1.255
"""

import argparse
import os
import socket
import sys

from core import protocol
from core.app import App

DEFAULT_TCP_PORT = 5000
DEFAULT_UDP_PORT = 9999


def guess_subnet_broadcast():
    """Best guess of the /24 broadcast address of the main network card.

    Connecting a UDP socket sends nothing; it only makes the OS choose the
    outgoing interface, whose address we can then read.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    if ip.startswith("127.") or ip == "0.0.0.0":
        return None
    return ".".join(ip.split(".")[:3] + ["255"])


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Peer-to-peer LAN chat and file sharing.")
    ap.add_argument("--name", help="your display name (no spaces or '|')")
    ap.add_argument("--port", type=int, default=DEFAULT_TCP_PORT,
                    help="TCP port for chat/files (default %(default)s; the next free "
                         "port is used if it is busy)")
    ap.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT,
                    help="UDP port for discovery (default %(default)s, same for everyone)")
    ap.add_argument("--bcast", action="append", metavar="ADDR",
                    help="broadcast address, may be repeated "
                         "(default: 255.255.255.255 and the local /24 broadcast)")
    ap.add_argument("--local", action="store_true",
                    help="loopback only: broadcast to 127.255.255.255 (testing on one PC "
                         "without a network)")
    ap.add_argument("--downloads", default="downloads",
                    help="folder for received files (default %(default)s)")
    ap.add_argument("--no-color", action="store_true", help="disable colored output")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    name = args.name
    while not name or not protocol.valid_name(name):
        if name:
            print("Invalid name: use 1-32 characters, no spaces and no '|'.")
        try:
            name = input("Your name: ").strip()
        except (EOFError, KeyboardInterrupt):
            return 1

    if args.local:
        bcast = ["127.255.255.255"]
    elif args.bcast:
        bcast = args.bcast
    else:
        bcast = ["255.255.255.255"]
        subnet = guess_subnet_broadcast()
        if subnet:
            bcast.append(subnet)

    app = App(name=name, tcp_port=args.port, udp_port=args.udp_port,
              bcast_addrs=bcast, downloads=os.path.abspath(args.downloads),
              color=not args.no_color)
    try:
        app.run()
    except OSError as e:
        print("[!] Cannot start: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
