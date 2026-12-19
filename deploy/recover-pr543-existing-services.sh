#!/usr/bin/env bash
# Recuperación exclusiva del PR 543; no despliega código ni realiza escrituras en PostgreSQL.
set -Eeuo pipefail
expected=bb8d14dc84cfaf4e9cda615d256aa25c8eab4fa6
test "$(git rev-parse HEAD)" = "$expected"
git diff --quiet
git diff --cached --quiet
test -s deploy/.env.production
echo "SHA_VPS_VERIFICADO: $expected"
# The predeploy dump was fully restored in an isolated DB during run 50441916414.
backup=deploy/backups/audit/factcentral_predeploy_20261219T041619Z.dump
latest=deploy/backups/audit/factcentral_20261219T152255Z.dump
for file in "$backup" "$latest"; do
  test -s "$file"
  test -s "$file.sha256"
  sha256sum -c "$file.sha256"
done
echo "RESPALDOS_EXISTENTES_VERIFICADOS"
compose=(docker compose --env-file deploy/.env.production -f deploy/docker-compose.production.yml)
"${compose[@]}" ps -a
# Guard: existing DB and backend must be healthy; use no build, pull, recreate or migration.
for service in db backend tunnel; do
  cid=$("${compose[@]}" ps -q "$service")
  test -n "$cid"
  test "$(docker inspect --format '{{.State.Running}}' "$cid")" = true
  if [ "$service" != tunnel ]; then
    test "$(docker inspect --format '{{.State.Health.Status}}' "$cid")" = healthy
  fi
done
echo "DB_BACKEND_TUNNEL_ACTIVOS"
# Read migration version only. PGOPTIONS disables data writes for this session.
version=$("${compose[@]}" exec -T db sh -c 'PGOPTIONS="-c default_transaction_read_only=on" psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select version_num from alembic_version"' </dev/null)
test "$version" = 0054
echo "MIGRACION_EXISTENTE: $version"
# Only pre-existing containers matching the previously built, local images.
declare -a to_start=()
for service in frontend correo_google_worker; do
  cid=$("${compose[@]}" ps -a -q "$service")
  test -n "$cid"
  test "$(printf '%s\n' "$cid" | wc -l)" -eq 1
  test "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$cid")" = fact-central-staging
  test "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$cid")" = "$service"
  image_id=$(docker image inspect --format '{{.Id}}' "fact-central-staging-$service")
  test "$(docker inspect --format '{{.Image}}' "$cid")" = "$image_id"
  echo "IMAGEN_EXISTENTE_VALIDADA: $service $image_id"
  if [ "$(docker inspect --format '{{.State.Running}}' "$cid")" != true ]; then
    to_start+=("$cid")
  fi
done
# Recover existing containers only; leave already-running services untouched.
if [ "${#to_start[@]}" -gt 0 ]; then
  docker start "${to_start[@]}"
fi
for attempt in $(seq 1 30); do
  frontend=$("${compose[@]}" ps -q frontend)
  worker=$("${compose[@]}" ps -q correo_google_worker)
  if [ -n "$frontend" ] && [ -n "$worker" ] &&
     [ "$(docker inspect --format '{{.State.Health.Status}}' "$frontend")" = healthy ] &&
     [ "$(docker inspect --format '{{.State.Running}}' "$worker")" = true ] &&
     curl -fsS --max-time 5 http://127.0.0.1:18080/health >/dev/null; then
    echo "HEALTH_LOCAL_OK"
    for service in db backend; do
      cid=$("${compose[@]}" ps -q "$service")
      test -n "$cid"
      test "$(docker inspect --format '{{.State.Health.Status}}' "$cid")" = healthy
    done
    "${compose[@]}" ps
    test "$(git rev-parse HEAD)" = "$expected"
    echo "RECUPERACION_VPS_OK"
    exit 0
  fi
  sleep 5
done
"${compose[@]}" ps -a
echo "::error::Servicios pendientes no superaron la verificacion"
exit 1
