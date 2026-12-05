# LAN Chat & File Sharing

A peer-to-peer chat program for the command line. Every user runs the same
program. It finds other users on the local network automatically (UDP
broadcast), shows who is online, opens a chat with the user you pick (TCP)
and can send files while you keep chatting.

Written in Python 3 with only the standard library (`socket`, `threading`).

## Features

| Feature | Transport | Notes |
|---|---|---|
| Peer discovery | UDP broadcast, port 9999 | presence every 3 s, removed after 10 s of silence |
| Online / away status | UDP | sent immediately after `/status` |
| Chat | TCP | several chats open at once, unread counters |
| File transfer | TCP (own connection) | progress in %, saved to `downloads/`, chat keeps working |
| Console UI | – | incoming messages never break the line you are typing |

## Requirements

- Python 3.8 or newer (Windows, Linux or macOS)
- No third-party packages

## Running

```bash
python lanchat.py --name Quan
```

Options:

| Option | Default | Meaning |
|---|---|---|
| `--name NAME` | asked at start | display name (1–32 characters, no spaces, no `\|`) |
| `--port N` | 5000 | TCP port for chat and files; the next free port is used if N is busy |
| `--udp-port N` | 9999 | discovery port, must be the same for everyone |
| `--bcast ADDR` | `255.255.255.255` + local /24 | broadcast address, may be repeated |
| `--local` | off | broadcast on loopback only (`127.255.255.255`), for one PC without a network |
| `--downloads DIR` | `downloads` | where received files are stored |
| `--no-color` | off | plain output |

### On two or more computers

1. Connect all computers to the same LAN / Wi-Fi.
2. On Windows, allow Python through the firewall (the first run shows a
   prompt; tick *Private networks*). Without this, broadcasts and incoming
   connections are blocked.
3. Run `python lanchat.py --name <your name>` on each computer.

If the network blocks broadcast (some campus Wi-Fi does), pass the subnet
broadcast address explicitly, e.g. `--bcast 192.168.1.255`, or open a chat by
address with `/connect <ip> <port>`.

### On one computer

Open several terminals:

```bash
python lanchat.py --name A --local
python lanchat.py --name B --local
python lanchat.py --name C --local
```

The TCP port is picked automatically (5000, 5001, 5002, ...). Every instance
binds UDP port 9999 with `SO_REUSEADDR` (and `SO_REUSEPORT` where available),
so all of them receive the broadcasts. Without `--local` it also works when the
computer is connected to a network.

## Commands

| Command | Description |
|---|---|
| `/list` | show online users with number, name, IP, port and status |
| `/chat <name\|number>` | open (or switch to) a chat |
| `<any text>` | send a message to the current chat partner |
| `/send <file>` | send a file to the current chat partner |
| `/leave` | close the current chat |
| `/status <online\|away>` | change your status |
| `/connect <ip> <port>` | open a chat by address |
| `/help` | show all commands |
| `/quit` | exit (Ctrl+C also works) |

Editing keys: Backspace, Esc (Windows) or Ctrl+U (Linux/macOS) clears the line.

### Example

```
$ python lanchat.py --name Quan
[*] Hello Quan! Listening on TCP port 5000
[*] Broadcasting presence on UDP port 9999 (to 255.255.255.255, 192.168.1.255)
[*] Minh is online (192.168.1.12:5000, online)
> /list
  1. Minh  (192.168.1.12:5000)  online
  2. Lan   (192.168.1.15:5000)  away
> /chat Minh
[*] Connected to Minh (192.168.1.12:5000)
[Quan] Hi Minh, are you ready for the demo?
[Minh] Yes! Send me the slides
[*] New message from Huy (1 unread)
> /send slides.pdf
[*] Sending slides.pdf (2.4 MB) to Minh ...
[*] Sending slides.pdf (2.4 MB) ... 100%  Done. (0.3 s, 8.1 MB/s)
> /quit
```

While a file is moving, the prompt shows the progress, e.g.
`[send slides.pdf 42%] > `.

## Protocol

### UDP (discovery)

One UTF-8 datagram per message, sent to the broadcast address on port 9999:

```
HELLO|<name>|<tcp_port>|<status>|<instance_id>     every 3 s
BYE|<name>|<tcp_port>|<instance_id>                when the program exits
```

`instance_id` is a random value chosen at start-up. It lets a program ignore
its own broadcasts and tells apart two users who picked the same name.

### TCP (chat and files)

TCP is a byte stream with no message boundaries, so every frame starts with a
one-line text header. The last field of the header is the payload length:

```
<TYPE>|<arg>|...|<length>\n<length bytes of payload>
```

| Frame | Direction | Meaning |
|---|---|---|
| `HELLO\|<name>\|<tcp_port>\|<chat\|file>\|0` | both, first frame | who I am and what this connection is for |
| `MSG\|<n>` + n bytes | both | one chat message (UTF-8) |
| `BYE\|0` | both | closing the chat |
| `FILE\|<filename>\|<n>` + n bytes | sender → receiver | file content |
| `FILE_OK\|0` | receiver → sender | file saved |
| `FILE_ERR\|<reason>\|0` | receiver → sender | file could not be saved |

The receiver reads until `\n` for the header, then loops on `recv()` until
exactly `<length>` bytes have arrived. A chat uses one long-lived connection;
every file uses a new connection, so a large transfer never delays messages.

## Thread model

| Thread | Waits for | Job |
|---|---|---|
| main | keyboard | read input, run commands, send messages |
| udp-broadcaster | 3 s timer (or `/status`) | send `HELLO` |
| udp-listener | UDP datagrams (1 s timeout) | update the online list, expire silent peers |
| tcp-acceptor | new connections | start a receiver thread per connection |
| tcp-receiver (one per connection) | that socket | chat: show/queue messages; file: save to disk |
| file-sender (one per transfer) | – | stream the file, show progress, wait for `FILE_OK` |

Shared data (online list, connections, unread messages, transfers) is guarded
by locks, and a separate console lock makes sure only one thread writes to the
screen at a time.

## Project layout

```
lanchat.py            entry point, command-line options
core/protocol.py      UDP/TCP message formats, framing (FrameReader)
core/discovery.py     UDP broadcaster and listener, online list
core/app.py           TCP chat, file transfer, command handling
core/console.py       input line that survives incoming messages
tests/                unit tests (framing) and an end-to-end test
docs/                 report, Wireshark capture and screenshots
```

## Testing

```bash
python -m unittest discover tests -v
```

- `test_protocol.py` sends frames one byte at a time, many frames in one
  `recv()`, truncated and malformed data, and checks that framing still works.
- `test_integration.py` starts two real instances on loopback and checks
  discovery, chatting in both directions, a 3 MB file transfer while chatting
  (byte-for-byte compare), status change and `/leave`.

Manual tests on two computers are listed in the report.

## Error handling

- Peer closes or crashes: a notice is shown and the chat is closed; the
  program keeps running.
- Connecting to a user who went offline: an error is shown (timeout 5 s).
- File not found: error before anything is sent.
- Interrupted transfer: both sides show an error and the receiver deletes the
  partial `.part` file.
- Unknown command or wrong arguments: a short usage message.

## Known limitations

- Messages are not encrypted.
- The input line is redrawn on a single row; typing past the terminal width
  still works but the redraw may look untidy.
