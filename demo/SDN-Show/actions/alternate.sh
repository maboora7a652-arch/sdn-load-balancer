#!/bin/bash
set -eo pipefail
printf '%s\n' 'py __import__('"'"'runpy'"'"').run_path('"'"'/home/fouad/sdn-project/experiments/link_failure_demo.py'"'"')['"'"'run_link_failure_demo'"'"'](net, source_name='"'"'h2'"'"', presentation=True)'
