#!/bin/bash
set -eo pipefail
SDN_ROUTING_MODE=balanced SDN_POLL_INTERVAL=5 SDN_LINK_CAPACITY_MBPS=100 SDN_CONGESTION_PERCENT=70 bash /home/fouad/sdn-project/run.sh controller 2>&1 | tee -a /tmp/sdn-controller-demo.log | grep --line-buffered -v 'C4 BANDWIDTH'
