#!/usr/bin/env bash
set -euo pipefail
# Run the new-user path in its own disposable checkout on the Actions runner.
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  trial=$(mktemp -d)
  git archive HEAD | tar -x -C "$trial"
  (
    cd "$trial"
    python3 quickstart.py
    if python3 quickstart.py; then echo "Unexpected second initialization"; exit 1; fi
    docker compose down
  )
fi
export POSTGRES_PASSWORD=ci-ephemeral PULSEWATCH_API_KEY=ci-ephemeral-test-only-long PULSEWATCH_POLICY_FILE=./deploy/ci.json
PULSEWATCH_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '/+' '_-')
export PULSEWATCH_ENCRYPTION_KEY
export PULSEWATCH_RETENTION_DAYS=80 PULSEWATCH_ALERT_LATENCY_MS=1275
docker compose config --format json | jq -e '[.services.api,.services.worker] | all(.environment.PULSEWATCH_RETENTION_DAYS == "80" and .environment.PULSEWATCH_ALERT_LATENCY_MS == "1275")'
docker compose build migrate
tmp=$(mktemp -d)
openssl req -x509 -nodes -newkey rsa:2048 -days 1 -keyout "$tmp/test.key" -out "$tmp/test.pem" -subj '/CN=127.0.0.1' -addext 'subjectAltName=IP:127.0.0.1'
ca=$(docker run --rm --entrypoint python pulsewatch:review -m certifi)
docker run --rm --entrypoint cat pulsewatch:review "$ca" > "$tmp/bundle"
cat "$tmp/test.pem" >> "$tmp/bundle"
printf 'services:\n  worker:\n    volumes:\n      - "%s:%s:ro"\n' "$tmp/bundle" "$ca" > "$tmp/ci.yml"
export COMPOSE_FILE="docker-compose.yml:$tmp/ci.yml"
docker compose up -d --wait --wait-timeout 150
docker compose exec -T worker python -m app.worker --healthcheck
for f in "$tmp/test.key" "$tmp/test.pem" .github/sink.py; do
  docker compose exec -T worker sh -c 'umask 077; cat > "/tmp/$1"' sh "$(basename "$f")" < "$f"
done
docker compose exec -dT worker python /tmp/sink.py
for i in {1..15}; do docker compose exec -T worker test -f /tmp/ready && break; sleep 1; done
docker compose exec -T worker test -f /tmp/ready
echo '[{"kind":"webhook","url":"https://127.0.0.1:9443/"}]' | docker compose exec -T worker python -m app.notify
api() { local path=$1; shift; curl -fsS -H 'X-API-Key: ci-ephemeral-test-only-long' -H 'Content-Type: application/json' "http://127.0.0.1:8000/api/v1/$path" "$@"; }
api monitors -d '{"name":"API","target_url":"http://api:8000/health"}'
api monitors -d '{"name":"CI-outage","target_url":"https://example.invalid/"}'
for i in 1 2; do api monitors/2/metrics -d '{"status_code":503,"latency_ms":30}'; done
for i in {1..30}; do docker compose exec -T worker test -f /tmp/delivered && break; sleep 1; done
docker compose exec -T worker test -f /tmp/delivered
api overview | jq -e 'any(.[]; .name=="API" and .latest.status_code==200)'
api alerts | jq -e 'any(.[]; .severity=="critical")'
docker compose exec -T api python -m alembic check
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U pulsewatch -c "INSERT INTO audit (actor,action,created_at) VALUES ('expired','CI',now()-interval '200 days')"
docker compose exec -T worker python -c 'from app.worker import cleanup; cleanup()'
docker compose exec -T db psql -U pulsewatch -Atc "SELECT count(*) FROM audit WHERE actor='expired'" | grep -x 0
