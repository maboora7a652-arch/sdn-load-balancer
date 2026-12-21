#!/bin/bash
set -eo pipefail
printf '%s\n' 'h16 iperf3 -s -1 -p 5201 > /tmp/sdn-manual-fattree-iperf3.log 2>&1 &'
