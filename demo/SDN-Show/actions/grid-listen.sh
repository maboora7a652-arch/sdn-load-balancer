#!/bin/bash
set -eo pipefail
printf '%s\n' 'h6 ss -ltn '"'"'sport = :5201'"'"''
