# Slides

reveal.js deck, all slides in `index.html`. Served by `serve.py` at <http://localhost:8765>.

## Styles to avoid

Avoid overly card-heavy slides. You can use them if they serve a purpose, but try alternative
layouts first.

## Which slide the user means

If a request about the slides doesn't name a specific slide, it is about the slide open in the
user's browser. Look it up first, for every such request, since the user moves between slides:

```bash
curl -s localhost:8765/slide
```

This returns the page's last report, e.g.
`{"number": 45, "id": "thanks", "title": "Thanks!", "h": 44, "v": 0, "url": "…/#/thanks", "time": "…"}`.

- Find the slide in `index.html` by `id` (`<section id="…">`), or by `title` if it has no `id`.
  `number` is the 1-based position in the deck; `h` and `v` are 0-based. `fragment`, if present,
  is the 0-based index of the last fragment shown (-1: none yet).
- Say which slide you are changing.
- `time` is when the slide was last reported, so an old time can just mean the user stayed on it.
- On `null`, a 404 or a refused connection, ask which slide is meant instead of guessing. `null`:
  the page has not reported since the server started, and focusing or reloading it fixes that.
  404: `serve.py` predates `/slide` and needs a restart. Refused: `serve.py` is not running.

## Screenshot of a slide

To see how a slide looks, e.g. after a change, get a 1920×1080 PNG from `serve.py` and read it:

```bash
curl -s localhost:8765/screenshot -o "$SCRATCH/slide.png"                    # current slide and fragment
curl -s 'localhost:8765/screenshot?slide=thanks&fragment=2' -o "$SCRATCH/slide.png"   # by id, or h/v
```

(`$SCRATCH`: your scratchpad directory.) It renders the deck from disk in a hidden Electron window,
so it shows saved changes without a reload and does not move the user's page. `fragment` is
0-based; leave it out with `slide=` for no fragments shown. On an error the body says why, as
text: 400 when no slide was reported and none was given, 500 when Electron is missing or fails.
A 404 means `serve.py` predates `/screenshot` and needs a restart.

## Commit every change

Commit after each change to the slides, without being asked, with a clear and concise commit message.

- One commit per change, so that each can be reverted on its own.
- Stage only the files that belong to the change, by name; never `git add -A`.
- If a file already has uncommitted changes that aren't yours, commit those separately first, so
  they stay recoverable and don't get mixed into your commit.
