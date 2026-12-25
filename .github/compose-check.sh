#!/usr/bin/env bash
set -euo pipefail
export POSTGRES_PASSWORD=ci-ephemeral PULSEWATCH_API_KEY=ci-ephemeral PULSEWATCH_POLICY_FILE=./deploy/ci.json
PULSEWATCH_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '/+' '_-')
export PULSEWATCH_ENCRYPTION_KEY
docker compose build migrate
docker compose up -d --wait --wait-timeout 150
docker compose exec -T worker python -m app.worker --healthcheck
# Limit trust in the ephemeral TLS certificate to this disposable worker.
tmp=$(mktemp -d)
openssl req -x509 -nodes -newkey rsa:2048 -days 1 -keyout "$tmp/test.key" -out "$tmp/test.pem" -subj '/CN=127.0.0.1' -addext 'subjectAltName=IP:127.0.0.1'
for f in "$tmp/test.key" "$tmp/test.pem" .github/sink.py; do docker compose cp "$f" worker:/tmp/; done
docker compose exec -T -u 0 worker sh -c 'chown 10001 /tmp/test.key && cat /tmp/test.pem >> "$(python -m certifi)"'
docker compose exec -dT worker python /tmp/sink.py
for i in {1..15}; do docker compose exec -T worker test -f /tmp/ready && break; sleep 1; done
docker compose exec -T worker test -f /tmp/ready
echo '[{"kind":"webhook","url":"https://127.0.0.1:9443/"}]' | docker compose exec -T worker python -m app.notify
api() { local path=$1; shift; curl -fsS -H 'X-API-Key: ci-ephemeral' -H 'Content-Type: application/json' "http://127.0.0.1:8000/api/v1/$path" "$@"; }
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
