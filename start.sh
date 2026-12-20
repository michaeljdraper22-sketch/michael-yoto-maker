#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
echo "Michael Yoto Maker — http://127.0.0.1:8766/"
exec python3 server.py
