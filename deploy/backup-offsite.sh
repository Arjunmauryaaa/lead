#!/bin/sh
# Optional: copy the daily backups off the server (run from cron on your own machine or another server).
#   */30 * * * *  sh backup-offsite.sh user@server /path/to/leadatlas
set -e
rsync -az --ignore-existing "$1:$2/data/backups/" "./leadatlas-backups/"
