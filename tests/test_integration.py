"""End-to-end test: two real instances on this machine (loopback broadcast).

They discover each other over UDP, chat over TCP and transfer a file.
Run:  python -m unittest tests.test_integration
"""

import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "lanchat.py")
UDP_PORT = "9989"


class Instance:
    def __init__(self, name, port, workdir):
        self.lines = []
        self.proc = subprocess.Popen(
            [sys.executable, SCRIPT, "--name", name, "--port", str(port),
             "--udp-port", UDP_PORT, "--local", "--no-color"],
            cwd=workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", bufsize=1)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.append(line.rstrip("\n"))

    def send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def wait_for(self, text, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if any(text in line for line in self.lines):
                return True
            time.sleep(0.1)
        raise AssertionError("%r not seen. Output:\n%s" % (text, "\n".join(self.lines)))

    def stop(self):
        try:
            self.send("/quit")
            self.proc.wait(5)
        except Exception:
            self.proc.kill()
            self.proc.wait(5)
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                stream.close()
            except Exception:
                pass


class TwoPeersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dir_a = os.path.join(self.tmp, "a")
        self.dir_b = os.path.join(self.tmp, "b")
        os.makedirs(self.dir_a)
        os.makedirs(self.dir_b)
        self.a = Instance("Alice", 15000, self.dir_a)
        self.b = Instance("Bob", 15100, self.dir_b)

    def tearDown(self):
        self.a.stop()
        self.b.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_discovery_chat_and_file(self):
        self.a.wait_for("Bob is online")
        self.b.wait_for("Alice is online")

        self.a.send("/chat Bob")
        self.a.wait_for("Connected to Bob")
        self.a.send("hello Bob")
        self.b.wait_for("New message from Alice (1 unread)")

        self.b.send("/chat Alice")
        self.b.wait_for("[Alice] hello Bob")
        self.b.send("hi Alice")
        self.a.wait_for("[Bob] hi Alice")

        data = os.urandom(3 * 1024 * 1024)
        with open(os.path.join(self.dir_a, "data.bin"), "wb") as f:
            f.write(data)
        self.a.send("/send data.bin")
        self.a.send("chatting during the transfer")
        self.a.wait_for("Done.")
        self.b.wait_for("Received data.bin")
        self.b.wait_for("[Alice] chatting during the transfer")
        self.assertTrue(filecmp.cmp(os.path.join(self.dir_a, "data.bin"),
                                    os.path.join(self.dir_b, "downloads", "data.bin"),
                                    shallow=False))

        self.a.send("/status away")
        self.b.wait_for("Alice is now away")

        self.a.send("/leave")
        self.b.wait_for("Alice left the chat")


if __name__ == "__main__":
    unittest.main()
