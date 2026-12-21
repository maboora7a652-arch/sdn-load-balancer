#!/bin/bash
set -eo pipefail
printf '%s\n' 'h16 ss -ltn '"'"'sport = :5201'"'"''
