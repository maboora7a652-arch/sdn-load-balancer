#!/bin/bash
set -eo pipefail
printf '%s\n' 'py __import__('"'"'runpy'"'"').run_path('"'"'/home/fouad/sdn-project/experiments/grid_demo.py'"'"', init_globals=dict(h1=h1,h3=h3,h5=h5,h6=h6)) and None'
