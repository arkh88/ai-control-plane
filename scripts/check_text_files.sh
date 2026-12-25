#!/usr/bin/env bash
# Fail on trailing whitespace or a missing final newline in tracked text files.
# Markdown is skipped (two trailing spaces can be an intentional line break).
set -euo pipefail

status=0

if git grep -nI -E '[[:space:]]+$' -- ':!*.md'; then
  echo "Trailing whitespace found (lines above)."
  status=1
fi

while IFS= read -r file; do
  if [[ -s "$file" ]] && grep -qI . "$file" && [[ -n "$(tail -c1 "$file")" ]]; then
    echo "Missing final newline: $file"
    status=1
  fi
done < <(git ls-files -- ':!*.md')

exit "$status"
