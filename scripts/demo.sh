#!/usr/bin/env bash
#
# Демо полного offline-pipeline:
#   трафик -> pcap -> CICFlowMeter -> adapter -> detection-service -> alerts
#
# Запуск:
#   ./scripts/demo.sh
#   make demo
#
# Переменные окружения:
#   CAPTURE_SECONDS=15  длительность записи pcap
#   DURATION=8          длительность HTTP flood
#   CONCURRENCY=30      число параллельных воркеров атаки
#
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

CAPTURE_SECONDS="${CAPTURE_SECONDS:-15}"
DURATION="${DURATION:-8}"
CONCURRENCY="${CONCURRENCY:-30}"

RUN_ID="$(date +%s)"
PCAP_NAME="demo-${RUN_ID}.pcap"
CSV_NAME="${PCAP_NAME}_Flow.csv"
HOST_PCAP="services/cicflowmeter/input/${PCAP_NAME}"
HOST_CSV="services/cicflowmeter/output/${CSV_NAME}"

cleanup() {
  rm -f "$HOST_PCAP" "$HOST_CSV"
  docker compose exec -T target-site rm -f "/tmp/${PCAP_NAME}" 2>/dev/null || true
}
trap cleanup EXIT

echo "==> [1/6] Поднимаю core-сервисы"
docker compose up -d --wait postgres target-site detection-service
docker compose up -d --wait adapter

echo "==> [2/6] Снимаю трафик ${CAPTURE_SECONDS}s (tcpdump в target-site)"
docker compose exec -d target-site sh -c \
  "rm -f /tmp/${PCAP_NAME}; exec timeout -s INT ${CAPTURE_SECONDS} tcpdump -i eth0 -w /tmp/${PCAP_NAME} tcp port 8000"
sleep 2

echo "==> [3/6] Генерирую HTTP flood (${DURATION}s, concurrency=${CONCURRENCY})"
if ! docker compose run --rm attack-generator \
  python cli.py http-flood --duration "$DURATION" --concurrency "$CONCURRENCY"; then
  echo "    ! Генератор атаки завершился с ошибкой, продолжаю с тем, что попало в pcap"
fi

echo "==> [4/6] Жду завершения записи и копирую pcap"
docker compose exec -T target-site sh -c \
  'i=0; while pidof tcpdump >/dev/null 2>&1; do i=$((i+1)); [ "$i" -gt 40 ] && break; sleep 1; done'
docker compose cp "target-site:/tmp/${PCAP_NAME}" "$HOST_PCAP"

echo "==> [5/6] CICFlowMeter: pcap -> CSV"
docker compose run --rm cicflowmeter "/tmp/pcap/input/${PCAP_NAME}" /tmp/pcap/output

echo "==> [6/6] Жду, пока adapter отправит потоки в детектор"
for _ in $(seq 1 40); do
  if docker compose logs --no-color adapter 2>/dev/null | grep -Fq "Done ${CSV_NAME}"; then
    break
  fi
  sleep 1
done

echo
echo "==> Результат adapter:"
docker compose logs --no-color --tail=8 adapter | sed 's/^/    /'

echo
echo "==> Последние алерты:"
docker compose exec -T postgres psql -U social -d social -c \
  "SELECT id, timestamp, src_ip, dst_ip, label, round(confidence::numeric, 3) AS confidence, message
   FROM alerts
   ORDER BY id DESC
   LIMIT 10;"

echo
echo "Готово. Дашборд: http://localhost:3000 (admin/admin), Prometheus: http://localhost:9090"
