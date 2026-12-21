#!/bin/bash
set -eo pipefail
printf '%s\n' 'h1 iperf3 -c 10.0.0.16 -p 5201 -u -b 5M -l 1400 -t 30 -i 1'
