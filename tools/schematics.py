#!/usr/bin/env python3
"""Export the KiCad schematics of the iteration 2 boards for the slides, in the colours of the deck.

Run from anywhere, after changing a schematic; needs kicad-cli. Writes assets/img/sch-*.svg, in mm of the A4 sheet,
the same units as data-view in index.html.
"""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

SLIDES = Path(__file__).resolve().parent.parent
KICAD = SLIDES.parent / 'KiCad'
BOARDS = {
    'usb-riser': 'ecal_controller',
    'heater-board': 'ecal_heater_control',
    'rf-riser': 'ecal_simple_solt',
}
COLOURS = {
    '#009600': '#75B54B',   # wires
    '#840000': '#DFEED5',   # symbols, global labels
    '#A90000': '#7EAE83',   # pin numbers
    '#006464': '#C3D6B8',   # references, values, pin names
    '#FFFFC2': '#14290F',   # symbol fill
    '#0F0F0F': '#75B54B',   # net names
    '#0000C2': '#7EAE83',   # notes and block frames
    '#000084': '#7EAE83',
    '#840084': '#3B5831',   # net class flags
    '#DC090D': '#EB5D9D',   # crosses of unpopulated parts
    '#484848': '#7EAE83',
    '#939390': '#5C665A', '#9B9B98': '#5C665A', '#A4A4A1': '#5C665A',   # unpopulated parts
}
DROP = {'heater-board': (185, 134.5, 272.5, 158.5)}   # left out of the picture: x0 y0 x1 y1 in mm; the switch truth table
POPULATE = {'heater-board'}   # draw the unpopulated parts like any other: no cross, not gray
STROKE = 1.4   # thicker lines than on paper, for the projector


def inside(path, box):
    xy = [float(n) for n in re.findall(r'-?\d+(?:\.\d+)?', path)]
    return all(box[0] <= x <= box[2] for x in xy[::2]) and all(box[1] <= y <= box[3] for y in xy[1::2])


def convert(svg, drop=None):
    svg = re.sub(r'<text\b.*?</text>', '', svg, flags=re.S)       # invisible, only there for searching
    svg = re.sub(r'<desc>.*?</desc>|<title>.*?</title>', '', svg, flags=re.S)
    svg = re.sub(r'#[0-9A-F]{6}', lambda m: COLOURS.get(m[0], m[0]), svg)
    svg = re.sub(r'stroke-width:([\d.]+)', lambda m: f'stroke-width:{float(m[1]) * STROKE:.3f}', svg)
    svg = re.sub(r'\d+\.\d{3,}', lambda m: f'{float(m[0]):.2f}'.rstrip('0').rstrip('.'), svg)
    svg = re.sub(r'\s+', ' ', svg)
    # text is one path per stroke: join them, except where a fill would change
    out, filled = [], False
    for tag in re.findall(r'<[^>]+>', svg):
        if tag.startswith('<g') and 'fill:' in tag:
            filled = 'fill:none' not in tag
        shape = drop and re.search(r' d="([ML\d\s.,Z-]+)"', tag)
        if shape and inside(shape[1], drop):
            continue
        path = re.fullmatch(r'<path d="([^"]*)" ?/>', tag)
        if path and not filled and out and out[-1].startswith('<path d="') and out[-1].endswith('" />'):
            out[-1] = out[-1][:-4] + path[1].strip() + '" />'
        else:
            out.append(f'<path d="{path[1].strip()}" />' if path else tag)
    return '\n'.join(out) + '\n'


with tempfile.TemporaryDirectory() as tmp:
    for name, board in BOARDS.items():
        source = KICAD / board
        if name in POPULATE:   # in a copy, the board itself keeps its flags
            source = Path(shutil.copytree(source, Path(tmp) / 'src' / board))
            sch = source / f'{board}.kicad_sch'
            sch.write_text(sch.read_text().replace('(dnp yes)', '(dnp no)'))
        subprocess.run(['kicad-cli', 'sch', 'export', 'svg', '--exclude-drawing-sheet', '--no-background-color',
                        '-o', tmp, source / f'{board}.kicad_sch'], check=True, stdout=subprocess.DEVNULL)
        target = SLIDES / 'assets/img' / f'sch-{name}.svg'
        target.write_text(convert((Path(tmp) / f'{board}.svg').read_text(), DROP.get(name)))
        print(target.relative_to(SLIDES), target.stat().st_size // 1024, 'kB')
