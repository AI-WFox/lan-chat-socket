"""Unit tests for message framing.  Run:  python -m unittest discover tests"""

import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import protocol as P  # noqa: E402


def sender(sock, data, step):
    """Send `data` in pieces of `step` bytes to imitate a slow network."""
    for i in range(0, len(data), step):
        sock.sendall(data[i:i + step])
    sock.close()


class FramingTest(unittest.TestCase):
    def roundtrip(self, data, step):
        a, b = socket.socketpair()
        t = threading.Thread(target=sender, args=(a, data, step))
        t.start()
        reader = P.FrameReader(b)
        frames = []
        try:
            while True:
                frames.append(reader.read_frame())
        except P.ConnectionClosed:
            pass
        t.join()
        b.close()
        return frames

    def test_messages_split_into_single_bytes(self):
        data = (P.encode_frame(P.T_HELLO, "Quan", 5000, "chat")
                + P.encode_msg("Xin chào | hello\nsecond line")
                + P.encode_msg("")
                + P.encode_frame(P.T_BYE))
        frames = self.roundtrip(data, 1)
        self.assertEqual([f[0] for f in frames], ["HELLO", "MSG", "MSG", "BYE"])
        self.assertEqual(frames[0][1], ["Quan", "5000", "chat"])
        self.assertEqual(frames[1][2].decode("utf-8"), "Xin chào | hello\nsecond line")
        self.assertEqual(frames[2][2], b"")

    def test_many_frames_in_one_recv(self):
        data = b"".join(P.encode_msg("m%d" % i) for i in range(500))
        frames = self.roundtrip(data, 1 << 20)
        self.assertEqual(len(frames), 500)
        self.assertEqual(frames[-1][2], b"m499")

    def test_file_payload_streamed(self):
        payload = os.urandom(300000)
        a, b = socket.socketpair()
        t = threading.Thread(target=sender,
                             args=(a, P.make_header(P.T_FILE, "x.bin", length=len(payload))
                                   + payload, 7777))
        t.start()
        reader = P.FrameReader(b, bufsize=1000)
        ftype, args, size = reader.read_header()
        got = b"".join(reader.iter_payload(size))
        t.join()
        b.close()
        self.assertEqual((ftype, args[0], size), ("FILE", "x.bin", len(payload)))
        self.assertEqual(got, payload)

    def test_truncated_payload_raises(self):
        data = P.make_header(P.T_MSG, length=10) + b"abc"
        a, b = socket.socketpair()
        sender(a, data, 100)
        with self.assertRaises(P.ConnectionClosed):
            P.FrameReader(b).read_frame()
        b.close()

    def test_bad_header_raises(self):
        a, b = socket.socketpair()
        sender(a, b"MSG|notanumber\nxx", 100)
        with self.assertRaises(P.ProtocolError):
            P.FrameReader(b).read_frame()
        b.close()

    def test_separator_in_field_is_escaped(self):
        hdr = P.make_header(P.T_FILE, "a|b\nc.txt", length=0)
        self.assertEqual(hdr, b"FILE|a_b c.txt|0\n")


class UdpTest(unittest.TestCase):
    def test_hello_roundtrip(self):
        msg = P.decode_udp(P.encode_hello("Lan", 5002, "away", "abcd1234"))
        self.assertEqual(msg, {"type": "HELLO", "name": "Lan", "port": 5002,
                               "status": "away", "id": "abcd1234"})

    def test_bye_roundtrip(self):
        msg = P.decode_udp(P.encode_udp_bye("Lan", 5002, "abcd1234"))
        self.assertEqual(msg["type"], "BYE")

    def test_garbage_is_ignored(self):
        for data in (b"", b"\xff\xfe", b"HELLO|x", b"HELLO|a|port|online|id", b"PING"):
            self.assertIsNone(P.decode_udp(data))

    def test_name_validation(self):
        self.assertTrue(P.valid_name("Minh"))
        self.assertTrue(P.valid_name("Nguyễn_An"))
        for bad in ("", "a b", "a|b", "x" * 33):
            self.assertFalse(P.valid_name(bad))


if __name__ == "__main__":
    unittest.main()
