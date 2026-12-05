# Documentation

| Path | Content |
|---|---|
| `report/LAN_Chat_Report.pdf` | Project report (Vietnamese): architecture, thread model, protocol, testing, Wireshark analysis |
| `report/latex/` | LaTeX source of the report |
| `captures/lanchat.pcapng` | Wireshark capture of the demo session (open with Wireshark) |
| `img/wireshark_udp_broadcast.png` | UDP presence broadcast (`udp.port==9999`) |
| `img/wireshark_tcp_handshake.png` | TCP three-way handshake (`tcp.stream==0`) |
| `img/wireshark_tcp_msg.png` | `MSG` frame inside a TCP segment |
| `img/demo_session.png` | Console of both users during the captured session |

Useful display filters for `lanchat.pcapng`:

```
udp.port==9999                     discovery broadcasts
tcp.flags.syn==1                   connection set-up (one per chat / file)
tcp.stream==0                      the chat connection
tcp.stream==1                      the file transfer connection
```
