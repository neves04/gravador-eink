#!/usr/bin/env bash
# Corre idf.py no ESP-IDF nativo se existir; senão num contentor Docker
# com a versão fixada. Exemplos:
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
    echo "ERRO: já há um monitor aberto em $port (talvez noutra janela/separador)." >&2
    echo "Fecha-o com Ctrl+X nessa janela, ou fecha todos com:" >&2
    echo "  docker stop \$(docker ps -q --filter ancestor=$IDF_IMAGE)" >&2
    exit 1
fi

docker_args=(--rm -v "$PWD":/project -w /project -e HOME=/tmp -u "$(id -u):$(id -g)")
if [[ -n "$port" ]]; then
    # /dev montado inteiro + regra cgroup para ttyACM (major 166): quando a placa
    # dorme/reinicia e o USB volta a aparecer, o monitor consegue religar-se.
    docker_args+=(-v /dev:/dev --device-cgroup-rule='c 166:* rmw'
                  --group-add "$(stat -c %g "$port")")
fi
[[ -t 0 ]] && docker_args+=(-it)

exec docker run "${docker_args[@]}" "$IDF_IMAGE" idf.py "$@"
