"""Console with a fixed input line at the bottom.

The terminal has no separate panes, so they are simulated: the last line is
always the prompt plus what the user has typed so far, and everything above
it is history. When another thread prints, the input line is erased with
'\\r\\033[K', the message is written, and the prompt is drawn again with the
same typed text. One lock serialises every write to the screen.

Keys are read one at a time: msvcrt.getwch() on Windows, and stdin in
non-canonical mode (termios) on Linux/macOS. If stdin is not a terminal
(e.g. input piped from a file), plain line-by-line reading is used.
"""

import codecs
import os
import sys
import threading

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    import msvcrt
else:
    import select
    import termios
    import tty

ERASE_LINE = "\r\033[K"

COLORS = {
    "info": "\033[36m",     # cyan
    "error": "\033[31m",    # red
    "me": "\033[32m",       # green
    "peer": "\033[33m",     # yellow
}
RESET = "\033[0m"


def enable_windows_ansi():
    """Turn on ANSI escape processing in the Windows console."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        os.system("")


class Console:
    def __init__(self, prompt="> ", color=True):
        self.prompt = prompt
        self.color = color and (sys.stdout.isatty() or IS_WINDOWS)
        self.lock = threading.RLock()
        self.buffer = []
        self.status = ""            # shown in front of the prompt, e.g. transfer %
        self.interactive = sys.stdin.isatty()
        self._closed = False
        if IS_WINDOWS:
            enable_windows_ansi()
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    # ------------------------------------------------------------ output --

    def _paint(self, s, kind):
        if self.color and kind in COLORS:
            return COLORS[kind] + s + RESET
        return s

    def _prompt_line(self):
        head = (self.status + " ") if self.status else ""
        return self._paint(head, "info") + self.prompt + "".join(self.buffer)

    def print(self, text, kind=None):
        """Print a line above the input line without breaking what is typed."""
        with self.lock:
            out = sys.stdout
            if self.interactive and not self._closed:
                out.write(ERASE_LINE + self._paint(text, kind) + "\n" + self._prompt_line())
            else:
                out.write(self._paint(text, kind) + "\n")
            out.flush()

    def info(self, text):
        self.print("[*] " + text, "info")

    def error(self, text):
        self.print("[!] " + text, "error")

    def set_status(self, text):
        """Change the short status shown before the prompt and redraw it."""
        with self.lock:
            if text == self.status:
                return
            self.status = text
            self._redraw()

    def _redraw(self):
        if self.interactive and not self._closed:
            sys.stdout.write(ERASE_LINE + self._prompt_line())
            sys.stdout.flush()

    def close(self):
        with self.lock:
            if self.interactive and not self._closed:
                sys.stdout.write(ERASE_LINE)
                sys.stdout.flush()
            self._closed = True

    # ------------------------------------------------------------- input --

    def read_line(self):
        """Block until the user presses Enter. Returns None on EOF/Ctrl+C."""
        if not self.interactive:
            line = sys.stdin.readline()
            return None if line == "" else line.rstrip("\r\n")
        if IS_WINDOWS:
            return self._read_line_windows()
        return self._read_line_posix()

    def _submit(self):
        """Finish the typed line. Commands stay visible in the history;
        chat text is erased because the program prints it as "[me] text"."""
        with self.lock:
            line = "".join(self.buffer)
            self.buffer.clear()
            if line.strip().startswith("/"):
                sys.stdout.write("\n" + self._prompt_line())
            else:
                sys.stdout.write(ERASE_LINE + self._prompt_line())
            sys.stdout.flush()
        return line

    def _type_char(self, ch):
        with self.lock:
            self.buffer.append(ch)
            sys.stdout.write(ch)
            sys.stdout.flush()

    def _backspace(self):
        with self.lock:
            if self.buffer:
                self.buffer.pop()
                self._redraw()

    def _clear_buffer(self):
        with self.lock:
            self.buffer.clear()
            self._redraw()

    def _read_line_windows(self):
        with self.lock:
            sys.stdout.write(ERASE_LINE + self._prompt_line())
            sys.stdout.flush()
        while True:
            ch = msvcrt.getwch()
            if ch in ("\r", "\n"):
                return self._submit()
            if ch == "\x03" or ch == "\x1a":      # Ctrl+C / Ctrl+Z
                return None
            if ch == "\x08":                      # Backspace
                self._backspace()
            elif ch == "\x1b":                    # Esc clears the line
                self._clear_buffer()
            elif ch in ("\x00", "\xe0"):          # arrows, F-keys: 2-char codes
                msvcrt.getwch()
            elif ch >= " ":
                self._type_char(ch)

    def _read_line_posix(self):
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")
        try:
            tty.setcbreak(fd)                     # no line buffering, no echo
            with self.lock:
                sys.stdout.write(ERASE_LINE + self._prompt_line())
                sys.stdout.flush()
            while True:
                b = os.read(fd, 1)
                if not b:
                    return None
                ch = decoder.decode(b)
                if not ch:
                    continue                      # middle of a UTF-8 sequence
                if ch in ("\r", "\n"):
                    return self._submit()
                if ch == "\x04":                  # Ctrl+D
                    if not self.buffer:
                        return None
                elif ch in ("\x7f", "\x08"):
                    self._backspace()
                elif ch == "\x15":                # Ctrl+U
                    self._clear_buffer()
                elif ch == "\x1b":
                    self._skip_escape(fd)
                elif ch >= " ":
                    self._type_char(ch)
        except KeyboardInterrupt:
            return None
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    @staticmethod
    def _skip_escape(fd):
        """Drop the rest of an escape sequence such as an arrow key."""
        while select.select([fd], [], [], 0.01)[0]:
            b = os.read(fd, 1)
            if b.isalpha() or b == b"~":
                break
