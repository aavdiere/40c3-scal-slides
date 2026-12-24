#!/usr/bin/env python3
"""Record the FieldFox screen to a video, e.g. as a fallback for the demo slide.

    tools/record_fieldfox.py assets/video/demo.webm        # Ctrl-C stops and finishes the file

The FieldFox allows one viewer at a time. If serve.py is running, this records its /fieldfox
stream, so the demo slide can show the screen meanwhile; otherwise it connects by itself.
Recording starts with the first picture. A lost connection freezes the picture until it is back.
Needs ffmpeg, numpy and Pillow.
"""

import argparse
import base64
import io
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

FPS = 25
SCALE = 2  # whole pixels, so 4:2:0 video keeps the thin coloured lines sharp


class Source:
    """Keeps the newest picture, as RGB bytes, in `frame`."""

    def __init__(self, url: str):
        self.frame, self.size, self.count, self.error = None, None, 0, None
        try:
            stream = urllib.request.urlopen(url, timeout=10)
            print(f"Recording from {url}", flush=True)
            target = self._from_server, stream
        except OSError:
            print("serve.py is not running; connecting to the FieldFox", flush=True)
            target = (self._from_fieldfox,)
        threading.Thread(target=self._run, args=target, daemon=True).start()

    def _run(self, read, *args) -> None:
        try:
            read(*args)
            self.error = "the stream ended"
        except Exception as e:
            self.error = str(e) or type(e).__name__

    def _set(self, size, frame: bytes) -> None:
        self.size, self.frame, self.count = size, frame, self.count + 1

    def _from_server(self, stream) -> None:
        from PIL import Image

        for line in stream:
            if line == b"data: lost\n":
                print("\nFieldFox: connection lost", flush=True)
            elif line.startswith(b"data: "):
                image = Image.open(io.BytesIO(base64.b64decode(line[6:]))).convert("RGB")
                self._set(image.size, image.tobytes())

    def _from_fieldfox(self) -> None:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from serve import FieldFoxHub

        hub, seq = FieldFoxHub(), 0
        hub.add()
        while True:
            new, frame = hub.wait(seq, 1)
            if new != seq and frame is not None:
                self._set((frame.shape[1], frame.shape[0]), frame.tobytes())
            seq = new


def main() -> None:
    p = argparse.ArgumentParser(description="Record the FieldFox screen to a WebM video.")
    p.add_argument("output", help="video to write, .webm; never overwritten")
    p.add_argument("--seconds", type=float, help="stop after this long (default: at Ctrl-C)")
    p.add_argument("--url", default="http://localhost:8765/fieldfox", help="stream of serve.py")
    a = p.parse_args()
    if os.path.exists(a.output):
        sys.exit(f"{a.output} exists already")

    stop = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())

    source = Source(a.url)
    while source.frame is None:
        if source.error:
            sys.exit(source.error)
        if stop.wait(0.05):
            sys.exit("stopped before the first picture")

    size = source.size
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-n", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-",
         "-vf", f"scale=iw*{SCALE}:ih*{SCALE}:flags=neighbor:out_color_matrix=bt709:out_range=tv,format=yuv420p",
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
         "-c:v", "libvpx-vp9", "-crf", "12", "-b:v", "0", "-g", str(2 * FPS),
         "-deadline", "realtime", "-cpu-used", "6", "-row-mt", "1", a.output],
        stdin=subprocess.PIPE, start_new_session=True)  # Ctrl-C is for this script only  # fmt: skip
    print("RECORDING", flush=True)
    start, written, first = time.monotonic(), 0, source.count
    try:
        while not stop.is_set() and not source.error:
            elapsed = time.monotonic() - start
            if a.seconds and elapsed >= a.seconds:
                break
            while written <= elapsed * FPS:  # constant rate: repeat the picture if it is still
                if source.size == size:
                    ffmpeg.stdin.write(source.frame)
                written += 1
            if sys.stdout.isatty():
                print(f"\r{elapsed:6.1f} s, {source.count - first} updates", end="", flush=True)
            stop.wait(1 / FPS)
    except BrokenPipeError:
        pass  # ffmpeg has said why
    if source.error:
        print(f"\nstopped: {source.error}", file=sys.stderr)
    try:
        ffmpeg.stdin.close()
    except BrokenPipeError:
        pass
    code = ffmpeg.wait()
    print(f"\n{a.output}: {written / FPS:.1f} s, {source.count - first} updates", flush=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
