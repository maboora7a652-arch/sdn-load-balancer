#!/bin/bash
set -eo pipefail
printf '%s\n' 'h6 iperf3 -s -1 -p 5201 > /tmp/sdn-manual-grid-iperf3.log 2>&1 &'
