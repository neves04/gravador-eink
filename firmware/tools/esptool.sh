#!/usr/bin/env bash
# Native esptool or via Docker. E.g.: tools/esptool.sh -p /dev/ttyACM0 flash_id
set -euo pipefail
IDF_IMAGE="${IDF_IMAGE:-espressif/idf:v5.5.1}"
if command -v esptool.py >/dev/null 2>&1; then exec esptool.py --chip esp32s3 "$@"; fi
port=""; args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == "-p" ]] && port="${args[i + 1]:-}"; done
d=(--rm -e HOME=/tmp -u "$(id -u):$(id -g)")
[[ -n "$port" ]] && d+=(--device "$port" --group-add "$(stat -c %g "$port")")
exec docker run "${d[@]}" "$IDF_IMAGE" esptool.py --chip esp32s3 "$@"
