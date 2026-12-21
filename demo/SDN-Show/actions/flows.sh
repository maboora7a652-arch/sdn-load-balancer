#!/bin/bash
set -eo pipefail
printf '%s\n' 'sh ovs-ofctl -O OpenFlow13 dump-flows s1'
