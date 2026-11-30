#!/usr/bin/env bash
# Save a PostgreSQL custom-format dump without printing database credentials.
set -euo pipefail
umask 077

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$project_dir"
backup_dir="${1:-$project_dir/backups}"
mkdir -p -- "$backup_dir"
backup_file="$backup_dir/aquarium_$(date -u +%Y%m%dT%H%M%SZ)_$$.dump"
temporary_file="$(mktemp "$backup_dir/.aquarium_backup.XXXXXX")"
trap 'rm -f -- "$temporary_file"' EXIT

docker compose exec -T db sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$temporary_file"
test -s "$temporary_file"
mv -- "$temporary_file" "$backup_file"
printf 'Резервная копия создана: %s\n' "$backup_file"
