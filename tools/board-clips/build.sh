#!/bin/bash
# Render the clips in which a board, or the case, leaves the exploded view (assets/video/<board>-out.webm) and returns (-in.webm), and
# the board where it lands (assets/img/board-<board>.webp), which the slide keeps showing.
# Needs kicad-cli, freecadcmd, electron, npm and ffmpeg, and a GPU to be quick. Usage: build.sh [work folder]
# PARTS="case" build.sh renders only that part.
# The camera in scene.html is the one of assets/img/scal-v2-exploded.webp: keep them the same.
set -e
here=$(cd "$(dirname "$0")" && pwd); slides=$here/../..; repo=$slides/..
work=${1:-$(mktemp -d)}; frames=90; fps=60; parts=${PARTS:-rf heater usb case}
electron=$(command -v electron || compgen -c electron | grep -E '^electron[0-9]+$' | sort -V | tail -1)
mkdir -p "$work"; cp "$here"/* "$repo"/CAD/*.FCStd "$work"; cd "$work"
wait_all() { for p in "$@"; do wait "$p"; done; }

# KiCad has no 3D model for the USB4110 footprint of J1. The USB4105 has the same body and pads: use it, in a copy.
usb=$work/ecal_controller; mkdir -p "$usb"; cp "$repo"/KiCad/ecal_controller/*.{kicad_pro,stp} "$usb"
sed 's/USB_C_Receptacle_GCT_USB4110\.step/USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal.step/' \
  "$repo/KiCad/ecal_controller/ecal_controller.kicad_pcb" >"$usb/ecal_controller.kicad_pcb"

jobs=()
for b in ecal_simple_solt ecal_controller ecal_heater_control; do
  pcb=$repo/KiCad/$b/$b.kicad_pcb; [ $b = ecal_controller ] && pcb=$usb/$b.kicad_pcb
  [ -f $b.glb ] || { kicad-cli pcb export glb -f --subst-models --include-tracks --include-pads --include-zones \
    --include-silkscreen --include-soldermask -o $b.glb "$pcb" >$b.log 2>&1 & jobs+=($!); }
done
[ -f top.stl ] || { freecadcmd case.py >case.log 2>&1 & jobs+=($!); }
[ -d node_modules/three ] || { npm i --silent --ignore-scripts three >npm.log 2>&1 & jobs+=($!); }
wait_all "${jobs[@]}"

python3 server.py & server=$!; trap 'kill $server' EXIT; sleep 1
rm -rf frames; jobs=()
for b in $parts; do
  "$electron" capture.js "http://127.0.0.1:8931/scene.html?b=$b&n=$frames" 2>/dev/null & jobs+=($!)
done
wait_all "${jobs[@]}"

jobs=()
for b in $parts; do
  [ "$(ls frames/$b | wc -l)" = $frames ] || { echo "$b: frames missing" >&2; exit 1; }
  ffmpeg -v error -y -i $(printf 'frames/%s/%03d.png' $b $((frames - 1))) -c:v libwebp -quality 90 "$slides/assets/img/board-$b.webp" & jobs+=($!)
  for way in out in; do
    ffmpeg -v error -y -framerate $fps -i frames/$b/%03d.png $([ $way = in ] && echo -vf reverse) -c:v libvpx-vp9 \
      -pix_fmt yuva420p -crf 22 -b:v 0 -row-mt 1 -auto-alt-ref 0 "$slides/assets/video/$b-$way.webm" & jobs+=($!)
  done
done
wait_all "${jobs[@]}"
ls -l "$slides"/assets/video/
