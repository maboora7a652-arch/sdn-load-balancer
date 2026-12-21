#!/bin/bash
set -eo pipefail
printf '%s\n' 'py __import__('"'"'runpy'"'"').run_path('"'"'/home/fouad/sdn-project/experiments/bandwidth_accuracy.py'"'"')['"'"'run'"'"'](net, target_name='"'"'h16'"'"', runs=1) and None'
