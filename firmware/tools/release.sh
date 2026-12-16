#!/usr/bin/env bash
# Builds the firmware and writes the files attached to a release:
#   dist/gravador-<version>-full.bin  whole flash image for a new board (write at 0x0,
#                                     e.g. from the browser with esptool-js)
#   dist/gravador-<version>-ota.bin   app only: upload it on the backend's settings page
#                                     and the recorders update themselves
set -euo pipefail
cd "$(dirname "$0")/.."
tools/idf.sh build
ver=$(sed -n 's/^set(PROJECT_VER "\(.*\)")/\1/p' CMakeLists.txt)
mkdir -p dist
cp build/gravador.bin "dist/gravador-$ver-ota.bin"
# Same offsets and flash settings as build/flash_args.
merge=(merge_bin -o "dist/gravador-$ver-full.bin" $(head -1 build/flash_args)
       $(tail -n +2 build/flash_args | sed 's#\([^ ]*\) \(.*\)#\1 build/\2#'))
if command -v esptool.py >/dev/null 2>&1; then
  esptool.py --chip esp32s3 "${merge[@]}"
else
  docker run --rm -e HOME=/tmp -u "$(id -u):$(id -g)" -v "$PWD":/w -w /w \
    "${IDF_IMAGE:-espressif/idf:v5.5.1}" esptool.py --chip esp32s3 "${merge[@]}"
fi
( cd dist && sha256sum "gravador-$ver-full.bin" "gravador-$ver-ota.bin" > "gravador-$ver.sha256" )
ls -l dist
