#!/usr/bin/env bash
# Runs idf.py from a native ESP-IDF if available, otherwise in a Docker
# container with the pinned version. Examples:
#   tools/idf.sh build
#   tools/idf.sh -p /dev/ttyACM0 flash monitor
set -euo pipefail
IDF_IMAGE="${IDF_IMAGE:-espressif/idf:v5.5.1}"
cd "$(dirname "$0")/.."

if command -v idf.py >/dev/null 2>&1; then
    exec idf.py "$@"
fi

port=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    [[ "${args[i]}" == "-p" ]] && port="${args[i + 1]:-}"
done

if [[ -n "$port" ]] && pgrep -f "idf_monitor.py -p $port" >/dev/null; then
    echo "ERROR: a monitor is already open on $port (maybe in another window/tab)." >&2
    echo "Close it with Ctrl+X in that window, or stop all of them with:" >&2
    echo "  docker stop \$(docker ps -q --filter ancestor=$IDF_IMAGE)" >&2
    exit 1
fi

docker_args=(--rm -v "$PWD":/project -w /project -e HOME=/tmp -u "$(id -u):$(id -g)")
if [[ -n "$port" ]]; then
    # Mount all of /dev plus a cgroup rule for ttyACM (major 166), so the monitor
    # can reconnect when the board sleeps/reboots and the USB device reappears.
    docker_args+=(-v /dev:/dev --device-cgroup-rule='c 166:* rmw'
                  --group-add "$(stat -c %g "$port")")
fi
[[ -t 0 ]] && docker_args+=(-it)

exec docker run "${docker_args[@]}" "$IDF_IMAGE" idf.py "$@"
