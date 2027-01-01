#!/usr/bin/env bash
# Hafızayı (state/ ve sıradaki türler) git'e kaydeder; başka iş araya girdiyse üstüne ekler.
git config user.name "musicai-bot"
git config user.email "musicai-bot@users.noreply.github.com"
git add -A state data/queue.json
git diff --cached --quiet || git commit -m "$1: $(date -u +'%F %H:%M')"
for i in 1 2 3 4 5; do
  git pull --rebase origin main && git push && exit 0
  sleep $((RANDOM % 8 + 3))
done
exit 1
