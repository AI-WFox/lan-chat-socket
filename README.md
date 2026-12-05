<div align="center">

# LAN Chat & File Sharing

**Serverless peer-to-peer chat for the local network, built directly on TCP and UDP sockets.**

[![tests](https://github.com/AI-WFox/lan-chat-socket/actions/workflows/tests.yml/badge.svg)](https://github.com/AI-WFox/lan-chat-socket/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-none-success)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="docs/img/demo_session.png" alt="Two peers chatting and sending a file" width="900">

</div>

Every user runs the same program. Peers find each other automatically with UDP
broadcast, show who is online, chat over TCP and send files while the
conversation keeps going. No server, no configuration and no third-party
packages: only the Python standard library (`socket`, `threading`).

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Commands](#commands)
- [How it works](#how-it-works)
- [Protocol](#protocol)
- [Wireshark captures](#wireshark-captures)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)

## Features

| | Feature | Details |
|---|---|---|
| 📡 | **Automatic discovery** | UDP broadcast every 3 s; peers silent for 10 s are dropped; online/offline notices |
| 🟢 | **Presence status** | `online` / `away`, announced immediately after a change |
| 💬 | **Multi-peer chat** | several conversations open at once, unread counters, switch with `/chat` |
| 📁 | **File transfer** | own TCP connection and thread per file, live percentage, end-to-end acknowledgement |
| ⌨️ | **Responsive console** | incoming messages never break the line you are typing |
| 🛡️ | **Robust** | length-prefixed framing, time-outs, partial files removed, clear errors instead of crashes |

## Quick start

Requires Python 3.9 or newer. Nothing to install.

```bash
git clone https://github.com/AI-WFox/lan-chat-socket.git
cd lan-chat-socket
python lanchat.py --name Quan
```

Run the same command with another name on a second computer in the same LAN /
Wi-Fi. On Windows, allow Python on **private networks** when the firewall asks.

**Several instances on one PC** (no network needed):

```bash
python lanchat.py --name A --local
python lanchat.py --name B --local
python lanchat.py --name C --local
```

The TCP port is chosen automatically (5000, 5001, 5002, ...).

<details>
<summary><b>All options</b></summary>

| Option | Default | Meaning |
|---|---|---|
| `--name NAME` | asked at start | display name (1–32 characters, no spaces, no `\|`) |
| `--port N` | `5000` | TCP port for chat and files; the next free port is used if busy |
| `--udp-port N` | `9999` | discovery port, the same for every peer |
| `--bcast ADDR` | `255.255.255.255` + local /24 | broadcast address, may be repeated |
| `--local` | off | loopback only (`127.255.255.255`), for one PC without a network |
| `--downloads DIR` | `downloads` | folder for received files |
| `--no-color` | off | plain output |

</details>

## Commands

| Command | Description |
|---|---|
| `/list` | show online users: number, name, address, status, unread count |
| `/chat <name\|number>` | open a chat, or switch to an open one |
| *any text* | send a message to the current chat partner |
| `/send <file>` | send a file to the current chat partner |
| `/leave` | close the current chat |
| `/status <online\|away>` | change your status |
| `/connect <ip> <port>` | open a chat by address (networks that block broadcast) |
| `/help` | show all commands |
| `/quit` | exit (Ctrl+C also works) |

While a file is moving, the prompt shows its progress: `[send slides.pdf 42%] > `.

## How it works

<p align="center"><img src="docs/img/architecture.png" alt="Architecture" width="850"></p>

Every blocking call runs in its own thread, so nothing can freeze the program:

| Thread | Waits for | Job |
|---|---|---|
| main | keyboard | read input, run commands, send messages |
| udp-broadcaster | 3 s timer or `/status` | send `HELLO` |
| udp-listener | datagrams (1 s time-out) | update the online list, expire silent peers |
| tcp-acceptor | new connections | start a receiver thread per connection |
| tcp-receiver ×N | its socket | chat: show or queue messages · file: save to disk |
| file-sender ×N | – | stream the file, update progress, wait for `FILE_OK` |

Shared state (peers, connections, unread queues, transfers) is guarded by
locks. A separate console lock makes sure only one thread writes to the screen
at a time.

### Typing while messages arrive

The console reads keys one at a time (`msvcrt` on Windows, `termios` on
Linux/macOS) and keeps them in a buffer. When a message arrives, the input line
is erased with `\r\033[K`, the message is printed, and the prompt is redrawn
with the text typed so far.

<p align="center"><img src="docs/img/redraw.png" alt="Input line redraw" width="760"></p>

## Protocol

**UDP – discovery** (one datagram, port 9999):

```
HELLO|<name>|<tcp_port>|<status>|<instance_id>     every 3 s
BYE|<name>|<tcp_port>|<instance_id>                on exit
```

`instance_id` is random per run: a peer ignores its own broadcasts and two users
may share a name.

**TCP – chat and files.** TCP is a byte stream, so each frame starts with a
one-line header whose last field is the payload length:

```
<TYPE>|<arg>|...|<length>\n<length bytes of payload>
```

| Frame | Direction | Meaning |
|---|---|---|
| `HELLO\|<name>\|<port>\|<chat\|file>\|0` | both, first frame | who I am, what the connection is for |
| `MSG\|<n>` + n bytes | both | one UTF-8 message |
| `BYE\|0` | both | closing the chat |
| `FILE\|<filename>\|<n>` + n bytes | sender → receiver | file content |
| `FILE_OK\|0` / `FILE_ERR\|<reason>\|0` | receiver → sender | result of the transfer |

The receiver reads up to `\n`, then loops on `recv()` until exactly `<length>`
bytes have arrived. A chat keeps one connection open; each file gets a new one,
so a large transfer never delays messages.

<p align="center"><img src="docs/img/sequence.png" alt="Message sequence" width="650"></p>

## Wireshark captures

The capture of the session above is in [`docs/captures/lanchat.pcapng`](docs/captures/lanchat.pcapng).

| UDP presence broadcast | TCP three-way handshake | `MSG` frame inside TCP |
|---|---|---|
| <img src="docs/img/wireshark_udp_broadcast.png" width="280"> | <img src="docs/img/wireshark_tcp_handshake.png" width="280"> | <img src="docs/img/wireshark_tcp_msg.png" width="280"> |
| `udp.port==9999` | `tcp.stream==0` | `tcp.len>0` |

The full analysis is in the [project report](docs/report/LAN_Chat_Report.pdf).

## Testing

```bash
python -m unittest discover tests -v
```

| Suite | Covers |
|---|---|
| `tests/test_protocol.py` | frames sent one byte at a time, 500 frames in one `recv()`, streamed file payload, truncated and malformed input, UDP format, name validation |
| `tests/test_integration.py` | two real processes: discovery, chat both ways, unread counter, 3 MB file while chatting (byte-for-byte check), status change, `/leave` |

The suite runs on Ubuntu and Windows with Python 3.9 and 3.13 on every push.

**Error handling at a glance**

| Situation | Behaviour |
|---|---|
| peer leaves or crashes | notice, chat closed, program keeps running |
| user went offline | connect error after at most 5 s |
| file missing | error before anything is sent |
| transfer interrupted | error on both sides, partial `.part` file deleted |
| file name exists | saved as `name (1).ext` |
| bad command / arguments | short usage message |

## Project structure

```
lan-chat-socket/
├── lanchat.py              entry point and command-line options
├── core/
│   ├── protocol.py         message formats and framing (FrameReader)
│   ├── discovery.py        UDP broadcaster, listener, online list
│   ├── app.py              TCP chat, file transfer, commands
│   └── console.py          input line that survives incoming messages
├── tests/                  unit and end-to-end tests
└── docs/
    ├── report/             project report (.docx, .pdf)
    ├── captures/           Wireshark capture
    └── img/                diagrams and screenshots
```

## Troubleshooting

| Problem | Fix |
|---|---|
| Peers do not see each other | allow Python through the firewall (private networks); check that both PCs are on the same subnet |
| PC has several adapters (VPN, VirtualBox) | pass the subnet broadcast, e.g. `--bcast 192.168.1.255` |
| Wi-Fi blocks broadcast (client isolation) | open the chat directly: `/connect 192.168.1.15 5000` |
| "TCP port 5000 is busy" | nothing to do, the next free port is used automatically |

## License

[MIT](LICENSE)
