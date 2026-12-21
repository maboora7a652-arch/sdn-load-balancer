#!/bin/bash
set -eo pipefail
curl -sS --max-time 3 http://127.0.0.1:8080/sdn/status | python3 -m json.tool
pgrep -af '[o]sken-manager'
