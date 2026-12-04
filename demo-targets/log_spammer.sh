#!/bin/sh
set -eu

echo "Starting bounded log spammer (protected by json-file max-size/max-file)"
i=0
while true; do
  i=$((i + 1))
  echo "$(date -Iseconds 2>/dev/null || date) [SPAM-$i] synthetic high-volume log payload 0123456789abcdef0123456789abcdef"
  if [ $((i % 200)) -eq 0 ]; then
    sleep 0.1
  fi
done

