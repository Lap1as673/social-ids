# MiniLink IDS — учебный стенд с ML-детектором атак

Учебный проект: уязвимая мини-соцсеть **MiniLink** + система обнаружения
вторжений (IDS), которая классифицирует сетевые потоки как «нормальные» или
«атаку».

> ⚠️ Проект содержит **намеренные уязвимости** и предназначен только для
> локального запуска в изолированной Docker-сети.

---

## Архитектура

```text
target-site :8000
      │  HTTP-трафик
      ▼
tcpdump (в контейнере target-site)
      │  pcap
      ▼
CICFlowMeter (docker compose run)
      │  CSV с признаками потоков
      ▼
adapter ── POST /predict ──► detection-service :8001
                                     │
                                     ▼
                              PostgreSQL (alerts)
                                     │
                                     ▼
                                  Grafana
```

| Сервис | Порт | Назначение |
|---|---:|---|
| `target-site` | 8000 | Уязвимая соцсеть на FastAPI + PostgreSQL |
| `detection-service` | 8001 | ML-детектор: `POST /predict`, `/metrics`, `/health` |
| `postgres` | 5432 | База данных `social` |
| `adapter` | — | Следит за CSV от CICFlowMeter и шлёт потоки в детектор |
| `cicflowmeter` | — | One-shot: pcap → CSV (профиль `tools`) |
| `attack-generator` | — | One-shot генератор трафика (профиль `attacks`) |
| `prometheus` | 9090 | Сбор метрик |
| `grafana` | 3000 | Дашборд: алерты, RPS, задержки |

`cicflowmeter` и `attack-generator` — одноразовые инструменты. Они не
запускаются через `make up`, а вызываются через `docker compose run`.

---

## Быстрый старт

Требования: Docker + Docker Compose, GNU Make. Для ML — Python 3.12.

```bash
make build      # собрать образы
make up         # запустить core + мониторинг
make seed       # наполнить БД тестовыми данными
```

Открыть [http://localhost:8000](http://localhost:8000).

- Пользователь: `alice`
- Пароль: `password123`
- Админы: `alice`, `admin`, `moderator`

Проверить состояние:

```bash
make ps
make logs                 # все сервисы
make logs SERVICE=adapter # только adapter
```

---

## Демо полного pipeline

```bash
make demo
```

Скрипт `scripts/demo.sh`:

1. поднимает `postgres`, `target-site`, `detection-service`, `adapter`;
2. снимает 15 секунд трафика через `tcpdump` внутри `target-site`;
3. запускает HTTP flood на 8 секунд;
4. прогоняет pcap через CICFlowMeter;
5. ждёт, пока `adapter` отправит потоки в детектор;
6. показывает последние алерты из PostgreSQL.

Параметры можно менять:

```bash
CAPTURE_SECONDS=30 DURATION=15 CONCURRENCY=50 make demo
```

После демо смотрите:

- Grafana — [http://localhost:3000](http://localhost:3000) (по умолчанию `admin` / `admin`);
- Prometheus — [http://localhost:9090](http://localhost:9090).

---

## Генерация трафика

Готовые команды:

```bash
make attack-normal     # нормальное поведение пользователей, 30 сек
make attack-flood      # HTTP flood, 15 сек
make attack-brute      # brute-force, 200 попыток
make attack-likes      # like flood, 500 лайков
make attack-slowloris  # slowloris, 30 сек / 100 соединений
```

Свои параметры — через CLI:

```bash
docker compose run --rm attack-generator python cli.py normal --duration 60

docker compose run --rm attack-generator python cli.py http-flood \
  --duration 30 --concurrency 100

docker compose run --rm attack-generator python cli.py brute-force \
  --user alice --attempts 500

docker compose run --rm attack-generator python cli.py like-flood \
  --user bob --post-id 1 --count 500

docker compose run --rm attack-generator python cli.py slowloris \
  --duration 30 --connections 100
```

---

## Pipeline вручную

Если нужно разобрать шаги по отдельности:

```bash
# 1. Запустить core-сервисы и adapter
docker compose up -d --wait postgres target-site detection-service adapter

# 2. Начать запись трафика (в фоне, 15 секунд)
docker compose exec -d target-site \
  timeout -s INT 15 tcpdump -i eth0 -w /tmp/traffic.pcap tcp port 8000

# 3. Сгенерировать трафик
docker compose run --rm attack-generator python cli.py http-flood --duration 8

# 4. Дождаться конца записи и забрать pcap
docker compose cp target-site:/tmp/traffic.pcap \
  services/cicflowmeter/input/traffic.pcap

# 5. pcap -> CSV
docker compose run --rm cicflowmeter \
  /tmp/pcap/input/traffic.pcap /tmp/pcap/output
```

`adapter` опрашивает `services/cicflowmeter/output` каждые 5 секунд,
дожидается стабилизации файла и отправляет каждый поток в
`detection-service`. Новые и изменённые CSV обрабатываются автоматически.

Посмотреть алерты:

```bash
make psql
```

```sql
SELECT id, timestamp, src_ip, dst_ip, label, confidence, message
FROM alerts
ORDER BY id DESC
LIMIT 20;
```

---

## ML-часть

Данные: CSV CIC-IDS2018 в `services/ml/data/raw/*.csv`.

```bash
make ml-setup        # venv + зависимости
make ml-prepare      # raw/*.csv -> data/processed/cicids2018_cleaned.parquet
make ml-train        # RandomForest + LightGBM + CatBoost (бинарная задача)
make ml-train-multi  # многоклассовая модель
```

Результаты:

- `services/ml/models/catboost_cicids.pkl` — модель, которую использует детектор;
- `services/ml/models/feature_cols.txt` — 24 признака модели;
- `services/ml/models/randomforest_cicids.pkl`, `lightgbm_cicids.pkl` — альтернативные модели;
- `services/ml/models/rf_multiclass.pkl`, `label_encoder.pkl` — многоклассовая модель.

### Важно про признаки

CICFlowMeter и CIC-IDS2018 называют одни и те же признаки по-разному
(`Total Fwd Packet` vs `Tot Fwd Pkts`, `Average Packet Size` vs `Pkt Size Avg`
и т.д.). Приведение имён и извлечение IP-адресов живёт в
`services/detection-service/app/features.py`:

- `normalize_flow()` — приводит входной словарь к 24 признакам модели;
- `extract_endpoints()` — достаёт `src_ip` / `dst_ip` из `Src IP` / `Dst IP`.

Без этого слоя 21 из 24 признаков молча превращались бы в нули.

### Ограничение

Модель обучена на сетевых потоках CIC-IDS2018. Прикладные атаки
(`http-flood`, `brute-force`, `like-flood`, `slowloris`) не гарантированно
попадают в класс «атака». Демо проверяет, что pipeline работает
end-to-end; для качественной детекции нужен свой датасет и переобучение.

---

## Мониторинг

- `target-site`: [http://localhost:8000/metrics](http://localhost:8000/metrics)
- `detection-service`: [http://localhost:8001/metrics](http://localhost:8001/metrics)
- Prometheus: [http://localhost:9090](http://localhost:9090)
- Grafana: [http://localhost:3000](http://localhost:3000) (по умолчанию `admin` / `admin`)

Если пароль Grafana был изменён и забыт:

```bash
docker compose exec grafana grafana cli admin reset-admin-password admin
```

Prometheus скрапит:

- `target-site:8000/metrics`
- `detection-service:8001/metrics`
- сам себя (`localhost:9090/metrics`)

Grafana-дашборд **MiniLink IDS Dashboard** (папка `MiniLink`) содержит:

- последние алерты из PostgreSQL;
- количество атак по минутам;
- HTTP RPS для `target-site` и `detection-service`;
- p95 задержки HTTP-запросов.

Provisioning лежит в `infra/grafana/`.

---

## Тесты

```bash
make test
```

Сейчас покрыт слой нормализации признаков и IP-адресов
(`services/tests/test_detection/test_features.py`). Тесты для `target-site`
пока являются заготовками.

---

## Полезные команды

| Команда | Что делает |
|---|---|
| `make help` | Список всех команд |
| `make build` | Собрать все образы, включая one-shot инструменты |
| `make up` | Запустить core + мониторинг |
| `make down` | Остановить и удалить контейнеры |
| `make restart` | `down` + `up` |
| `make ps` | Статус контейнеров |
| `make logs SERVICE=adapter` | Логи конкретного сервиса |
| `make seed` | Наполнить БД тестовыми данными |
| `make demo` | Полный pipeline pcap → alerts |
| `make test` | Запустить pytest |
| `make shell` | Shell внутри `target-site` |
| `make psql` | `psql` в PostgreSQL |
| `make admin ADMIN_USER=alice` | Выдать пользователю права админа |
| `make clean` / `make reset` | Удалить контейнеры и volumes |

---

## Структура репозитория

```text
.
├── docker-compose.yml
├── Makefile
├── README.md
├── infra/
│   ├── prometheus/prometheus.yml
│   └── grafana/
│       ├── dashboards/ids-dashboard.json
│       └── provisioning/
├── scripts/
│   └── demo.sh
└── services/
    ├── target-site/       # уязвимая соцсеть
    ├── detection-service/ # ML-детектор
    ├── adapter/           # CSV -> /predict
    ├── cicflowmeter/      # input/ и output/ для CICFlowMeter
    ├── attack-generator/  # генератор нормального трафика и атак
    ├── ml/                # подготовка данных и обучение моделей
    └── tests/             # pytest
```

---

## Известные ограничения

- `.env` с dev-секретами и паролями лежит в репозитории — только для локального запуска.
- `prometheus:latest` и `grafana:latest` не зафиксированы по версии.
- K8s-манифесты в `services/infra/k8s/` — пустые заготовки.
- Нет CI и Alembic-миграций; схема создаётся через `create_all`.
- Нет alerting rules в Prometheus и retention-политики для `alerts`.
- `cicflowmeter` может предупреждать о «disordered packets» — для демо это не критично.
