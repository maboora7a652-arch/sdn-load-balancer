#!/bin/bash
set -eo pipefail
printf '%s\n' 'py __import__('"'"'runpy'"'"').run_path('"'"'/home/fouad/sdn-project/experiments/link_failure_demo.py'"'"', init_globals=dict(net=net)) and None'
