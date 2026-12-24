# 40C3 talk slides — SCal

reveal.js deck for *Liberating RF calibration: build your own electronic calibration module*
(40C3, Hardware track, Day 2, 28 Dec 2026 12:30–13:10),
converted from the Claude Slides artifact draft (2026-12-13).

- `index.html` — all slides, 1920×1080, speaker notes in `<aside class="notes">`
- `css/theme.css` — 40C3 "Model Citizens" style (Jersey 10 headings, Hack body)
- `assets/img`, `assets/fonts` — photos, plots, 40C3 logos, Hack and Jersey 10 fonts
- `assets/video` — boards flying out of the exploded view and back, rendered by `tools/board-clips/build.sh`

## Present

Serve the folder (browsers block some features on `file://`):

```bash
python3 serve.py
```

Open <http://localhost:8765>. Press `S` for the speaker view with notes, `F` for fullscreen,
`?` for all shortcuts.

### MIDI controller

An Arturia BeatStep Pro drives the interactive slides through Web MIDI. Pad C (forward) goes to the
previous slide and pad D (reverse) to the next, skipping animations. Pad B steps one animation back and
the upper pad C one forward, like the arrow keys. In browsers that refuse
Web MIDI, such as the one built into VS Code, the page falls back to `/midi`, where `serve.py`
streams the controller's messages (Linux only). This also works when `index.html` is opened as a
file, as VS Code's *Open in Integrated Browser* does, as long as `serve.py` runs on its default port. `python3 -m http.server` still serves the slides,
but without that fallback.

### FieldFox screen

The demo slide shows the live screen of the FieldFox, which `serve.py` reads over LAN (Remote
Display, TCP 987; needs numpy and Pillow). It is found on `10.42.0.x` by its MAC address (ARP, Linux
only), also when it is connected later or its address changes; for one elsewhere use `python3
serve.py --fieldfox <address>`. Without a FieldFox the slide
shows its title and a button that plays `assets/video/fieldfox-demo.webm`, if that file exists.

When it starts, `serve.py` loads the state saved on the FieldFox as `SLIDES.sta` (over SCPI, once, as
soon as the FieldFox is reachable). To change it, save a new state under that name on the FieldFox.
`--state <file>` loads another one, `--state ""` none.

`tools/record_fieldfox.py <file.webm>` records that screen to a video until Ctrl-C, also while the
slide shows it.

### Current slide

The page reports its current slide to `serve.py`; `curl localhost:8765/slide` returns the last
report as JSON. `curl localhost:8765/screenshot -o slide.png` saves a 1920×1080 PNG of that slide
(or of `?slide=<id or h/v>&fragment=<n>`), rendered in a hidden Electron window; this needs
`electron` on `PATH` (or `SLIDES_ELECTRON`) and a graphical session.

## Offline

The deck needs no network: reveal.js 5.2.1 (`assets/reveal.js`) and the Jersey 10 font
(`assets/fonts`) are included, each with its licence. To update reveal.js, replace those files with
`dist/reveal.css`, `dist/reveal.js`, `plugin/notes/notes.js` and `LICENSE` from the npm package.
