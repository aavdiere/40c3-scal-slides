#!/usr/bin/env python3
"""Show the screen of a Keysight FieldFox over LAN: a Linux stand-in for cerhost60.exe.

    tools/fieldfox_view.py 10.42.0.50                 # live window, view only
    tools/fieldfox_view.py 10.42.0.50 --scale 2
    tools/fieldfox_view.py 10.42.0.50 --control       # also send mouse and keyboard
    tools/fieldfox_view.py 10.42.0.50 --png shot.png  # save one frame and exit

The FieldFox runs Windows CE's Remote Display server. Protocol (TCP 987, little-endian), as
read from the client; the server talks first and nothing has to be sent to it:

    info     0x130 bytes: u32 size, magic, width, height, bits per pixel; name at 0x11c
    then messages, each starting with a u32 type:
      0  full screen  20-byte header (first u32: number of u16 words), then RLE words
      1  palette      u32 size, then size bytes of B,G,R,0
      2  row update   repeated: u16 row (0xffff ends), u16 number of words, RLE words
      3  config       12 bytes
      4  nothing
    RLE words are (u16 count, u16 value) pairs.
    input: mouse u16 event, x, y; keyboard u16 0x100 (down) or 0x101 (up), u16 virtual key
"""

import argparse
import socket
import struct
import sys
import threading
import time

import numpy as np

PORT = 987
INFO_SIZE = 0x130
MAGIC = 0x6A6D6D30


class Screen:
    def __init__(self, host: str, port: int = PORT):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        info = self._read(INFO_SIZE)
        size, magic, self.width, self.height, self.bpp = struct.unpack_from("<5I", info)
        self.name = info[0x11C:].split(b"\0")[0].decode("latin-1")
        if size != INFO_SIZE or magic != MAGIC:
            raise ValueError(f"unknown protocol version: size {size:#x}, magic {magic:#x}")
        if self.bpp not in (2, 4, 8, 16):
            raise ValueError(f"unsupported depth: {self.bpp} bits per pixel")
        if not (0 < self.width <= 4096 and 0 < self.height <= 4096):
            raise ValueError(f"implausible size: {self.width}x{self.height}")
        self.stride = self.width * self.bpp // 16  # in u16 words
        self.words = np.full(self.stride * self.height, 0xFFFF, dtype="<u2")
        self.palette = np.full((256, 3), 255, dtype=np.uint8)
        self.sock.settimeout(None)  # a still screen may send nothing

    def _read(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            part = self.sock.recv(min(n - len(buf), 1 << 16))
            if not part:
                raise ConnectionError("the FieldFox closed the connection")
            buf += part
        return bytes(buf)

    def _u16(self) -> int:
        return struct.unpack("<H", self._read(2))[0]

    def _u32(self) -> int:
        return struct.unpack("<I", self._read(4))[0]

    def _put(self, start: int, nwords: int) -> None:
        pairs = np.frombuffer(self._read(nwords * 2), dtype="<u2")
        pairs = pairs[: len(pairs) // 2 * 2]
        data = np.repeat(pairs[1::2], pairs[::2])[: max(0, len(self.words) - start)]
        self.words[start : start + len(data)] = data

    def update(self) -> bool:
        """Handle one message; True if the picture changed."""
        kind = self._u32()
        if kind == 0:
            nwords = struct.unpack_from("<I", self._read(20))[0]
            if nwords > 4 * len(self.words) + 4:
                raise ValueError(f"implausible screen update of {nwords} words")
            self._put(0, nwords)
        elif kind == 1:
            size = self._u32()
            if size > 1024:
                raise ValueError(f"palette too large: {size} bytes")
            raw = np.frombuffer(self._read(size), dtype=np.uint8)
            colors = raw[: size // 4 * 4].reshape(-1, 4)
            self.palette[: len(colors)] = colors[:, 2::-1]
        elif kind == 2:
            while (row := self._u16()) != 0xFFFF:
                self._put(row * self.stride, self._u16())
        elif kind == 3:
            self._read(12)
            return False
        elif kind == 4:
            return False
        else:
            raise ValueError(f"unknown message type {kind}")
        return True

    def rgb(self) -> np.ndarray:
        """The picture as a height x width x 3 array."""
        if self.bpp == 16:
            p = self.words.reshape(self.height, -1)
            r, g, b = p >> 11, (p >> 5) & 63, p & 31
            return np.dstack((r * 255 // 31, g * 255 // 63, b * 255 // 31)).astype(np.uint8)
        data = self.words.view(np.uint8)
        shifts = np.arange(8 - self.bpp, -1, -self.bpp, dtype=np.uint8)  # leftmost pixel first
        index = (data[:, None] >> shifts) & ((1 << self.bpp) - 1)
        return self.palette[index.reshape(self.height, -1)]

    def send(self, *values: int) -> None:
        self.sock.sendall(struct.pack(f"<{len(values)}H", *(v & 0xFFFF for v in values)))

    def close(self) -> None:
        self.sock.close()


def ppm(rgb: np.ndarray, scale: int = 1) -> bytes:
    rgb = rgb.repeat(scale, 0).repeat(scale, 1)
    return b"P6 %d %d 255\n" % (rgb.shape[1], rgb.shape[0]) + rgb.tobytes()


# X11 keysym -> Windows virtual key; letters and digits are handled separately
KEYS = {
    "Return": 0x0D, "KP_Enter": 0x0D, "Escape": 0x1B, "BackSpace": 0x08, "Tab": 0x09,
    "space": 0x20, "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28, "Delete": 0x2E,
    "Prior": 0x21, "Next": 0x22, "End": 0x23, "Home": 0x24, "period": 0xBE, "minus": 0xBD,
    "KP_Decimal": 0x6E, "KP_Subtract": 0x6D, "Shift_L": 0x10, "Shift_R": 0x10,
    "Control_L": 0x11, "Control_R": 0x11, "Alt_L": 0x12, "Alt_R": 0x12,
    **{f"F{i}": 0x6F + i for i in range(1, 13)}, **{f"KP_{i}": 0x60 + i for i in range(10)},
}  # fmt: skip


def virtual_key(keysym: str) -> int | None:
    if len(keysym) == 1 and keysym.isascii() and keysym.isalnum():
        return ord(keysym.upper())
    return KEYS.get(keysym)


def show(host: str, port: int, scale: int, control: bool) -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title(f"FieldFox {host}")
    root.resizable(False, False)
    label = tk.Label(root, text=f"Connecting to {host}...", bd=0, padx=0, pady=0)
    label.pack()
    lock = threading.Lock()
    shared: dict = {"screen": None, "frame": None, "status": None}

    def receive() -> None:
        while True:
            screen = None
            try:
                screen = Screen(host, port)
                with lock:
                    shared.update(screen=screen, status=f"FieldFox {host} {screen.name}")
                while True:
                    if screen.update():
                        frame = screen.rgb()
                        with lock:
                            shared["frame"] = frame
            except (OSError, ValueError) as e:
                print(f"{host}: {e}; retrying", file=sys.stderr)
                with lock:
                    shared.update(screen=None, status=f"FieldFox {host}: {e}")
                if screen:
                    screen.close()
                time.sleep(3)

    def draw() -> None:
        with lock:
            frame, status = shared["frame"], shared["status"]
            shared.update(frame=None, status=None)
        if status:
            root.title(status)
        if frame is not None:
            image = tk.PhotoImage(data=ppm(frame, scale), format="ppm")
            label.configure(image=image, text="")
            label.image = image  # Tk keeps no reference of its own
        root.after(40, draw)

    def send(*values: int) -> None:
        with lock:
            screen = shared["screen"]
        if screen:
            try:
                screen.send(*values)
            except OSError:
                pass  # receive() notices and reconnects

    if control:
        for button, down in ((1, 0x02), (2, 0x20), (3, 0x08)):
            for event, code in ((f"<ButtonPress-{button}>", down),
                                (f"<ButtonRelease-{button}>", down * 2)):  # fmt: skip
                label.bind(event, lambda e, c=code: send(c, e.x // scale, e.y // scale))
            label.bind(f"<B{button}-Motion>", lambda e: send(0, e.x // scale, e.y // scale))

        def key(code: int, keysym: str) -> None:
            if (vk := virtual_key(keysym)) is not None:
                send(code, vk)

        root.bind("<KeyPress>", lambda e: key(0x100, e.keysym))
        root.bind("<KeyRelease>", lambda e: key(0x101, e.keysym))

    threading.Thread(target=receive, daemon=True).start()
    draw()
    root.mainloop()


def save(host: str, port: int, scale: int, path: str) -> None:
    from PIL import Image

    screen = Screen(host, port)
    screen.sock.settimeout(10)
    while True:  # until the first full screen; a palette may come before or just after it
        if screen.update() and (screen.words != 0xFFFF).any():
            break
    screen.sock.settimeout(0.5)
    try:
        for _ in range(5):
            screen.update()
    except TimeoutError:
        pass
    rgb = screen.rgb().repeat(scale, 0).repeat(scale, 1)
    Image.fromarray(rgb).save(path)
    screen.close()
    print(f"{path}: {screen.name} {screen.width}x{screen.height}, {screen.bpp} bits per pixel")


def main() -> None:
    p = argparse.ArgumentParser(description="Show the screen of a FieldFox over LAN.")
    p.add_argument("host", help="IP address of the FieldFox")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--scale", type=int, default=1, choices=(1, 2, 3))
    p.add_argument("--control", action="store_true", help="send mouse and keyboard to it")
    p.add_argument("--png", metavar="FILE", help="save one frame and exit")
    a = p.parse_args()
    if a.png:
        try:
            save(a.host, a.port, a.scale, a.png)
        except (OSError, ValueError) as e:
            sys.exit(f"{a.host}: {e}")
    else:
        show(a.host, a.port, a.scale, a.control)


if __name__ == "__main__":
    main()
