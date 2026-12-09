#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$0")"
root=$PWD
case "${1:-}" in
    controller)
        # Optional old labels remain accepted as metadata, never as discovery gates.
        topology=${2:-auto}
        case "$topology" in
            grid) topology=mynetwork ;;
            fattree) topology=fattree4 ;;
            auto|mynetwork|fattree4) ;;
            *) echo "Choose auto, grid or fattree for the controller label." >&2; exit 2 ;;
        esac
        export SDN_TOPOLOGY="$topology"
        exec "$HOME/sdn-lab/.venv/bin/osken-manager" --observe-links \
            --ofp-tcp-listen-port 6653 "$root/vm-source/rest_api_controller.py" ;;
    network)
        case "${2:-grid}" in
            grid) topology=mynetwork ;;
            fattree) topology=fattree4 ;;
            *) echo "Choose grid or fattree." >&2; exit 2 ;;
        esac
        exec sudo mn --custom "$root/vm-source/custom_topology.py" --topo "$topology" \
            --mac --switch ovs,protocols=OpenFlow13 --link tc \
            --controller=remote,ip=127.0.0.1,port=6653 ;;
    dashboard) exec python3 "$root/dashboard/serve.py" ;;
    *) echo "Usage: bash run.sh controller [auto|grid|fattree], network [grid|fattree], or dashboard"; exit 2 ;;
esac
