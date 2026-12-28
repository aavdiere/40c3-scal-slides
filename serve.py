#!/usr/bin/env python3
"""Serve the slides, and stream local MIDI input to browsers without Web MIDI.

VS Code's built-in browser refuses navigator.requestMIDIAccess(). index.html then
falls back to GET /midi, a server-sent event stream with one JSON array of message
bytes per event, e.g. [176, 10, 65].

Linux only (ALSA raw MIDI, /dev/snd/midiC*D*), standard library only. The devices
are open only while a page listens to /midi, so they stay free for other programs.

GET /fieldfox streams the screen of the FieldFox the same way (found on 10.42.0.x by its MAC
address, unless --fieldfox gives an address): each event is
a base64 PNG, or "lost" when the connection drops. It is connected only while a page
listens. This part needs numpy and Pillow, and tools/fieldfox_view.py.

At the start, or once it is reachable, the FieldFox recalls the state saved on it as SLIDES.sta
(--state <file> for another one, --state "" for none).

The page also POSTs its current slide to /slide; GET /slide returns the last report
as JSON (null if there is none), e.g. curl localhost:8765/slide.

GET /screenshot returns a 1920×1080 PNG of the current slide, as last reported, at its
current fragment; ?slide=<id or h/v> and ?fragment=<n> pick another. It renders the deck
in a hidden Electron window (electron on PATH, or $SLIDES_ELECTRON), which needs the
graphical session serve.py was started from. That window does not report to /slide.
"""
import argparse
import base64
import functools
import glob
import http.server
import io
import json
import os
import queue
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

DEVICES = "/dev/snd/midiC*D*"
RESCAN = 1.0        # s between looks for newly plugged devices
KEEPALIVE = 2.0     # s of silence before a comment is sent, which detects closed pages
FIELDFOX_NET = "10.42.0."    # where to look for the FieldFox
FIELDFOX_MAC = "00:08:ee:"   # its vendor prefix (Logic Product Development)
FIELDFOX_PORT = 987          # Windows CE Remote Display, one viewer at a time
SCPI_PORT = 5025
STATE = "SLIDES.sta"          # state file on the FieldFox, recalled at the start
ARP_GAP = 0.01      # s between ARP requests; a burst stalls the FieldFox for seconds
ARP_WAIT = 0.5      # s for hosts to answer ARP
FRAME_TIME = 0.04   # s between FieldFox frames, at least
RETRY = 3.0         # s between attempts to reach the FieldFox
SHOT_TIMEOUT = 30   # s before a screenshot is given up

# Run by Electron: load the deck at a slide, wait for it to settle, write a PNG.
SHOT_JS = r"""
const { app, BrowserWindow, session } = require('electron');
const fs = require('fs'), path = require('path');
const [url, out] = process.argv.slice(-2);
app.setPath('userData', path.join(path.dirname(out), 'electron'));
app.commandLine.appendSwitch('force-device-scale-factor', '1');
app.whenReady().then(async () => {
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((wc, perm, cb) => cb(false));   // no Web MIDI
  ses.setPermissionCheckHandler(() => false);
  // Keep this window from reporting its slide or opening the MIDI devices.
  ses.webRequest.onBeforeRequest({ urls: ['*://*/slide*', '*://*/midi*'] }, (d, cb) => cb({ cancel: true }));
  const w = new BrowserWindow({ show: false, width: 1920, height: 1080, useContentSize: true,
                                webPreferences: { offscreen: true } });
  await w.loadURL(url);
  await w.webContents.executeJavaScript(`(async () => {
    await new Promise(r => Reveal.isReady() ? r() : Reveal.on('ready', r));
    await document.fonts.ready;
    await Promise.all([...document.images].map(i => i.decode().catch(() => {})));
  })()`);
  await new Promise(r => setTimeout(r, 500));                    // let scripts draw
  fs.writeFileSync(out, (await w.webContents.capturePage()).toPNG());
  app.quit();
});
"""


def find_electron():
    if os.environ.get("SLIDES_ELECTRON"):
        return os.environ["SLIDES_ELECTRON"]
    if shutil.which("electron"):
        return shutil.which("electron")
    found = [f for d in os.environ.get("PATH", "").split(os.pathsep)      # e.g. Arch's electron43
             for f in glob.glob(os.path.join(d, "electron[0-9]*")) if os.access(f, os.X_OK)]
    return max(found, key=lambda f: int(re.sub(r"\D", "", os.path.basename(f)) or 0), default=None)


class Parser:
    """Split a raw MIDI byte stream into channel messages; skips SysEx and real-time."""

    def __init__(self):
        self.status, self.data = 0, []

    def feed(self, chunk):
        for b in chunk:
            if b >= 0xF8:                       # real-time bytes may occur anywhere
                continue
            if b >= 0x80:
                self.status, self.data = (b if b < 0xF0 else 0), []
            elif self.status:
                self.data.append(b)
                if len(self.data) == (1 if self.status & 0xF0 in (0xC0, 0xD0) else 2):
                    yield [self.status, *self.data]
                    self.data = []              # keep the status: running status


class MidiHub:
    """Reads every MIDI input while there are listeners and hands them the messages."""

    def __init__(self):
        self.lock, self.listeners, self.running = threading.Lock(), set(), False

    def add(self):
        q = queue.Queue()
        with self.lock:
            self.listeners.add(q)
            if not self.running:
                self.running = True
                threading.Thread(target=self._run, daemon=True).start()
        return q

    def remove(self, q):
        with self.lock:
            self.listeners.discard(q)

    def _run(self):
        inputs, poller, next_scan = {}, select.poll(), 0.0      # inputs: fd → (path, parser)
        try:
            while True:
                with self.lock:
                    if not self.listeners:
                        self.running = False
                        return
                if time.monotonic() >= next_scan:
                    self._open_new(inputs, poller)
                    next_scan = time.monotonic() + RESCAN
                for fd, _ in poller.poll(250):
                    path, parser = inputs[fd]
                    try:
                        chunk = os.read(fd, 1024)
                    except BlockingIOError:
                        continue
                    except OSError:
                        chunk = b""
                    if not chunk:                               # unplugged
                        print(f"MIDI: closed {path}", flush=True)
                        poller.unregister(fd)
                        os.close(fd)
                        del inputs[fd]
                        continue
                    for msg in parser.feed(chunk):
                        with self.lock:
                            for q in self.listeners:
                                q.put(msg)
        finally:
            for fd in inputs:
                os.close(fd)

    @staticmethod
    def _open_new(inputs, poller):
        # Each open() of a device claims its next free input port, so open until it refuses
        # (the BeatStep Pro has two ports).
        for path in sorted(glob.glob(DEVICES)):
            while True:
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError:                                 # all ports open, here or elsewhere
                    break
                inputs[fd] = (path, Parser())
                poller.register(fd, select.POLLIN)
                print(f"MIDI: listening on {path}", flush=True)


def find_fieldfox():
    """The address of the FieldFox on FIELDFOX_NET, by its MAC address in the ARP table."""
    for sweep in False, True:       # first try what the kernel already knows
        if sweep:
            fill_arp_table()
        with open("/proc/net/arp") as f:
            rows = [line.split() for line in f][1:]
        for host, mac in ((r[0], r[3].lower()) for r in rows):
            if host.startswith(FIELDFOX_NET) and mac.startswith(FIELDFOX_MAC) and answers(host):
                return host
    raise OSError(f"not found on {FIELDFOX_NET}x")


def fill_arp_table():
    """Make the kernel ask for the MAC address of every host on FIELDFOX_NET."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_DONTROUTE, 1)     # only on a direct link
        s.setblocking(False)
        for i in range(1, 255):
            try:
                s.sendto(b"", (f"{FIELDFOX_NET}{i}", 9))
            except OSError:
                pass
            time.sleep(ARP_GAP)
    time.sleep(ARP_WAIT)


def answers(host):
    """Whether `host` is up: an old address can linger in the ARP table."""
    try:
        socket.create_connection((host, SCPI_PORT), 4).close()
    except ConnectionRefusedError:
        pass
    except OSError:
        return False
    return True


def recall_state(address, name):
    """Load the state file `name` on the FieldFox, once; waits until it is reachable."""
    host, last_error = (address or "").partition(":")[0], None
    while True:
        try:
            with socket.create_connection((host or find_fieldfox(), SCPI_PORT), 5) as s:
                s.settimeout(30)
                replies = s.makefile("rb")
                s.sendall(f'*CLS\nMMEM:LOAD:STAT "{name}"\nINIT:CONT 1\n*OPC?\n'.encode())   # it loads on hold
                replies.readline()
                s.sendall(b"SYST:ERR?\n")
                error = replies.readline().decode("latin-1").strip()
                s.sendall(b"INST:GTL\n")                        # front panel back in control
            ok = error.lstrip("+").startswith("0,")
            print(f"FieldFox: loaded {name}" if ok else f"FieldFox: cannot load {name}: {error}", flush=True)
            return
        except OSError as e:
            if str(e) != last_error:
                last_error = str(e)
                print(f"FieldFox: {name} not loaded yet: {e}; retrying", flush=True)
            time.sleep(RETRY)


class FieldFoxHub:
    """Follows the FieldFox screen while there are listeners; they wait for a new `seq`."""

    def __init__(self, address=None):
        host, _, port = (address or "").partition(":")
        self.address = (host, int(port or FIELDFOX_PORT))       # no host: look for it
        self.cond = threading.Condition()
        self.listeners, self.running, self.screen = 0, False, None
        self.seq, self.frame = 0, None                          # frame: RGB array, None if not connected

    def add(self):
        with self.cond:
            self.listeners += 1
            if not self.running:
                self.running = True
                threading.Thread(target=self._run, daemon=True).start()

    def remove(self):
        with self.cond:
            self.listeners -= 1
            if not self.listeners and self.screen:
                try:
                    self.screen.sock.shutdown(socket.SHUT_RDWR)     # ends the blocking read in _run
                except OSError:
                    pass

    def wait(self, seq, timeout):
        """The newest (seq, frame), after waiting for one newer than `seq`."""
        with self.cond:
            self.cond.wait_for(lambda: self.seq != seq, timeout)
            return self.seq, self.frame

    def _publish(self, frame):
        with self.cond:
            self.seq, self.frame = self.seq + 1, frame
            self.cond.notify_all()

    def _run(self):
        last_error = None
        while True:
            with self.cond:
                if not self.listeners:
                    self.running = False
                    return
            screen = None
            try:
                sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
                try:
                    from fieldfox_view import Screen
                finally:
                    sys.path.pop(0)
                host, port = self.address
                host = host or find_fieldfox()
                screen = Screen(host, port)
                # A still screen sends nothing, so let TCP notice a pulled cable.
                for level, option, value in ((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
                                             (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 2),
                                             (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 1),
                                             (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)):
                    screen.sock.setsockopt(level, option, value)
                with self.cond:
                    self.screen = screen
                    wanted = self.listeners > 0
                print(f"FieldFox: connected to {host}, {screen.width}x{screen.height}", flush=True)
                last_error, drawn = None, False
                while wanted:
                    if screen.update():
                        drawn = drawn or (screen.words != 0xFFFF).any()     # not just a palette
                        if drawn:
                            self._publish(screen.rgb())
            except (OSError, ValueError, ImportError) as e:
                with self.cond:
                    wanted = self.listeners > 0
                if wanted and str(e) != last_error:             # once, not on every retry
                    last_error = str(e)
                    print(f"FieldFox: {self.address[0] + ': ' if self.address[0] else ''}{e}; retrying", flush=True)
            finally:
                with self.cond:
                    self.screen = None
                if screen:
                    screen.close()
            if self.frame is not None:
                self._publish(None)
            if wanted:
                time.sleep(RETRY)


class Handler(http.server.SimpleHTTPRequestHandler):
    hub = MidiHub()
    fieldfox = FieldFoxHub()
    slide = None        # last report from a page
    static = False      # set per request, once it turns out to be for a file

    def do_GET(self):
        if self.path.split("?")[0] == "/midi":
            self.stream_midi()
        elif self.path.split("?")[0] == "/fieldfox":
            self.stream_fieldfox()
        elif self.path.split("?")[0] == "/slide":
            body = json.dumps(Handler.slide, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.split("?")[0] == "/screenshot":
            self.screenshot()
        else:
            super().do_GET()

    def send_head(self):
        self.static = True
        return super().send_head()

    def end_headers(self):
        # Files: the browser asks each time whether its copy is still current (304 if so), so a
        # reloaded page or a reopened speaker view never shows an old deck.
        if self.static:
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_POST(self):
        if self.path != "/slide":
            self.send_error(404)
            return
        # Only from the slides: this server, or index.html opened as a file.
        if self.headers.get("Origin") not in (None, "null", "file://", f"http://{self.headers.get('Host')}"):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 4096:
                raise ValueError
            report = json.loads(self.rfile.read(length))
            if not isinstance(report, dict):
                raise ValueError
        except ValueError:
            self.send_error(400)
            return
        Handler.slide = {**report, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        self.send_response(204)
        self.end_headers()

    def reply(self, code, body, ctype="text/plain; charset=utf-8"):
        body = body if isinstance(body, bytes) else (body + "\n").encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def screenshot(self):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        current = Handler.slide or {}
        if "slide" in query:
            slide, fragment = query["slide"][0].strip("/"), query.get("fragment", [None])[0]
        elif "h" in current:
            slide = f"{current['h']}/{current.get('v', 0)}"
            fragment = query.get("fragment", [current.get("fragment")])[0]
        else:
            self.reply(400, "No slide reported yet: pass ?slide=<id or h/v>, or focus the slides page.")
            return
        try:
            fragment = -1 if fragment is None else int(fragment)
        except ValueError:
            self.reply(400, "fragment must be an integer.")
            return
        if fragment >= 0:                       # reveal.js hashes: #/h/v/f or #/id/f
            slide += f"/0/{fragment}" if slide.isdigit() else f"/{fragment}"
        electron = find_electron()
        if not electron:
            self.reply(500, "Electron not found: put electron on PATH or set SLIDES_ELECTRON.")
            return
        port = self.server.server_address[1]
        url = f"http://localhost:{port}/#/{urllib.parse.quote(slide, safe='/')}"
        with tempfile.TemporaryDirectory(prefix="slides-shot-") as tmp:
            script, out = os.path.join(tmp, "shot.js"), os.path.join(tmp, "shot.png")
            with open(script, "w") as f:
                f.write(SHOT_JS)
            try:
                run = subprocess.run([electron, script, url, out], capture_output=True, text=True,
                                     timeout=SHOT_TIMEOUT, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                self.reply(504, f"Electron took over {SHOT_TIMEOUT} s (no graphical session?).")
                return
            if not os.path.exists(out):
                self.reply(500, f"Electron failed ({run.returncode}):\n{run.stderr[-2000:]}")
                return
            with open(out, "rb") as f:
                self.reply(200, f.read(), "image/png")

    def start_events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin")
        if origin in ("null", "file://"):       # index.html opened as a file, not from this server
            self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()

    def stream_fieldfox(self):
        self.start_events()
        self.fieldfox.add()
        seq, shown = None, False
        try:
            self.wfile.write(b": connected\n\n")
            while True:
                new, frame = self.fieldfox.wait(seq, KEEPALIVE)
                if new == seq or (frame is None and not shown):
                    out = b": keepalive\n\n"
                elif frame is None:
                    out, shown = b"data: lost\n\n", False
                else:
                    from PIL import Image
                    png = io.BytesIO()
                    Image.fromarray(frame).save(png, "PNG", compress_level=1)
                    out, shown = b"data: " + base64.b64encode(png.getvalue()) + b"\n\n", True
                seq = new
                self.wfile.write(out)
                time.sleep(FRAME_TIME)
        except OSError:                                         # page closed
            pass
        finally:
            self.fieldfox.remove()

    def stream_midi(self):
        self.start_events()
        q = self.hub.add()
        try:
            self.wfile.write(b": connected\n\n")
            while True:
                try:
                    out = f"data: {json.dumps(q.get(timeout=KEEPALIVE))}\n\n"
                except queue.Empty:
                    out = ": keepalive\n\n"
                self.wfile.write(out.encode())
        except OSError:                                         # page closed
            pass
        finally:
            self.hub.remove(q)


def main():
    ap = argparse.ArgumentParser(description="Serve the slides with a MIDI bridge at /midi and the FieldFox screen at /fieldfox.")
    ap.add_argument("port", nargs="?", type=int, default=8765)
    ap.add_argument("--fieldfox", metavar="HOST[:PORT]",
                    help="FieldFox to show on the demo slide (default: look for it on 10.42.0.x)")
    ap.add_argument("--state", default=STATE, metavar="FILE",
                    help='state file on the FieldFox to load at the start, "" for none (default: %(default)s)')
    args = ap.parse_args()
    port, Handler.fieldfox = args.port, FieldFoxHub(args.fieldfox)
    handler = functools.partial(Handler, directory=os.path.dirname(os.path.abspath(__file__)))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Slides at http://localhost:{port}", flush=True)
        if args.state:
            threading.Thread(target=recall_state, args=(args.fieldfox, args.state), daemon=True).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
