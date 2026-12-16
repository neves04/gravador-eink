#!/usr/bin/env bash
# Draws the recorder's screens with the firmware's own ui.c on the PC (gcc + ImageMagick)
# and writes docs/images/screens.png. Needs managed_components/ (run tools/idf.sh build once).
set -euo pipefail
cd "$(dirname "$0")"
F=../..
Q=$F/managed_components/espressif__qrcode
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
printf 'Send the budget to the client\tAna\nBook the meeting room for Friday\t\nReview the contract draft\tRui?\n' > "$out/tasks.txt"
sed "s#SYNC_TASKS_FILE#\"$out/tasks.txt\"#" $F/main/ui.c > "$out/ui_host.c"
gcc -O1 -Dtime=fake_time -I stub -I $F/main -I $F/components/display/include -I $F/components/storage/include \
  -I $F/components/board/include -I $F/components/buttons/include -I $Q/include -I $Q \
  scenes.c "$out/ui_host.c" $F/components/display/gfx.c $F/components/display/font*.c $Q/*.c -o "$out/scenes"
(cd "$out" && ./scenes)
for s in home rec tasks setup; do
  magick "$out/$s.pbm" -scale 200% -fill '#2a2a2a' -opaque black -fill '#ebeae4' -opaque white \
    -bordercolor '#ebeae4' -border 12 -bordercolor '#d6d5cf' -border 2 "$out/$s.png"
done
magick "$out"/{home,rec,tasks,setup}.png -background white -splice 16x0 +append -chop 16x0 -strip \
  ../../../docs/images/screens.png
echo "wrote docs/images/screens.png"
