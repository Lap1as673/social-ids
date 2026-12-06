# ==============================================================================
# Makefile для проекта MiniLink IDS
# ==============================================================================

# Переменные
DOCKER_COMPOSE = docker compose
ML_DIR = services/ml
VENV = $(ML_DIR)/venv
PYTHON = $(VENV)/bin/python
PIP = $(VENV)/bin/pip
TEST_VENV = .venv-test
SERVICE ?=
ADMIN_USER ?= alice

# Цвета для вывода
GREEN  = \033[0;32m
YELLOW = \033[0;33m
RED    = \033[0;31m
NC     = \033[0m # No Color

.PHONY: help build up down restart logs ps seed clean \
        demo test \
        ml-setup ml-prepare ml-train ml-train-multi \
        attack-normal attack-flood attack-brute attack-likes attack-slowloris \
        shell psql admin reset

# ------------------------------------------------------------------------------
# Помощь
# ------------------------------------------------------------------------------
help:
	@echo -e "$(GREEN)Доступные команды:$(NC)"
	@echo -e "  $(YELLOW)make build$(NC)          - Собрать все Docker-образы"
	@echo -e "  $(YELLOW)make up$(NC)             - Запустить core + мониторинг"
	@echo -e "  $(YELLOW)make down$(NC)           - Остановить и удалить контейнеры"
	@echo -e "  $(YELLOW)make restart$(NC)        - Перезапустить контейнеры"
	@echo -e "  $(YELLOW)make logs$(NC)           - Показать логи (SERVICE=name — только сервис)"
	@echo -e "  $(YELLOW)make ps$(NC)             - Показать статус контейнеров"
	@echo -e "  $(YELLOW)make seed$(NC)           - Наполнить БД тестовыми данными"
	@echo -e "  $(YELLOW)make clean$(NC)          - Полностью удалить контейнеры и volumes"
	@echo -e "  $(YELLOW)make reset$(NC)          - Синоним make clean"
	@echo -e ""
	@echo -e "$(GREEN)Демо и тесты:$(NC)"
	@echo -e "  $(YELLOW)make demo$(NC)           - pcap -> CICFlowMeter -> detector -> alerts"
	@echo -e "  $(YELLOW)make test$(NC)           - Запустить pytest"
	@echo -e ""
	@echo -e "$(GREEN)ML-команды:$(NC)"
	@echo -e "  $(YELLOW)make ml-setup$(NC)       - Создать venv и установить зависимости"
	@echo -e "  $(YELLOW)make ml-prepare$(NC)     - Очистить и подготовить данные CIC-IDS"
	@echo -e "  $(YELLOW)make ml-train$(NC)       - Обучить бинарные модели (RF, LGBM, CatBoost)"
	@echo -e "  $(YELLOW)make ml-train-multi$(NC) - Обучить многоклассовую модель"
	@echo -e ""
	@echo -e "$(GREEN)Атаки:$(NC)"
	@echo -e "  $(YELLOW)make attack-normal$(NC)  - Нормальный трафик"
	@echo -e "  $(YELLOW)make attack-flood$(NC)   - HTTP Flood"
	@echo -e "  $(YELLOW)make attack-brute$(NC)   - Brute-force"
	@echo -e "  $(YELLOW)make attack-likes$(NC)   - Like flood"
	@echo -e "  $(YELLOW)make attack-slowloris$(NC) - Slowloris"
	@echo -e ""
	@echo -e "$(GREEN)Отладка:$(NC)"
	@echo -e "  $(YELLOW)make shell$(NC)          - Shell в target-site"
	@echo -e "  $(YELLOW)make psql$(NC)           - psql в PostgreSQL"
	@echo -e "  $(YELLOW)make admin$(NC)          - Выдать админа (ADMIN_USER=alice)"

# ------------------------------------------------------------------------------
# Docker Compose
# ------------------------------------------------------------------------------
build:
	@echo -e "$(GREEN)🔨 Сборка Docker-образов...$(NC)"
	$(DOCKER_COMPOSE) --profile '*' build

up:
	@echo -e "$(GREEN)🚀 Запуск контейнеров...$(NC)"
	$(DOCKER_COMPOSE) up -d --wait
	@echo -e "$(GREEN)✅ Готово. Сайт: http://localhost:8000$(NC)"

down:
	@echo -e "$(YELLOW)🛑 Остановка контейнеров...$(NC)"
	$(DOCKER_COMPOSE) down

restart: down up

logs:
	$(DOCKER_COMPOSE) logs -f $(SERVICE)

ps:
	$(DOCKER_COMPOSE) ps

seed:
	@echo -e "$(GREEN)🌱 Наполнение БД тестовыми данными...$(NC)"
	$(DOCKER_COMPOSE) exec target-site python seed.py

clean:
	@echo -e "$(RED)🧹 Полная очистка (контейнеры + volumes)...$(NC)"
	$(DOCKER_COMPOSE) --profile '*' down -v --remove-orphans
	@echo -e "$(GREEN)✅ Очищено.$(NC)"

reset: clean

# ------------------------------------------------------------------------------
# Демо и тесты
# ------------------------------------------------------------------------------
demo:
	@echo -e "$(GREEN)🎬 Запуск полного pipeline...$(NC)"
	./scripts/demo.sh

test:
	@echo -e "$(GREEN)🧪 Запуск тестов...$(NC)"
	@test -d $(TEST_VENV) || python3 -m venv $(TEST_VENV)
	$(TEST_VENV)/bin/pip install -q -r services/tests/requirements.txt
	$(TEST_VENV)/bin/python -m pytest services/tests -q

# ------------------------------------------------------------------------------
# ML (работает внутри venv на хосте)
# ------------------------------------------------------------------------------
ml-setup:
	@echo -e "$(GREEN)🐍 Создание venv и установка зависимостей...$(NC)"
	python3.12 -m venv $(VENV)
	$(PIP) install --upgrade pip setuptools wheel
	$(PIP) install -r $(ML_DIR)/requirements.txt -i https://mirror.yandex.ru/mirrors/pypi/simple/
	@echo -e "$(GREEN)✅ venv готов. Активация: source $(VENV)/bin/activate$(NC)"

ml-prepare:
	@echo -e "$(GREEN)🧹 Подготовка данных CIC-IDS...$(NC)"
	cd $(ML_DIR) && $(PYTHON) prepare_data.py

ml-train:
	@echo -e "$(GREEN)🧠 Обучение бинарных моделей...$(NC)"
	cd $(ML_DIR) && $(PYTHON) train_cicids.py

ml-train-multi:
	@echo -e "$(GREEN)🧠 Обучение многоклассовой модели...$(NC)"
	cd $(ML_DIR) && $(PYTHON) -c "from train_cicids import load_and_prepare, train_multiclass; \
	df, cols, target = load_and_prepare(binary=False); \
	train_multiclass(df, cols, target)"

# ------------------------------------------------------------------------------
# Генератор атак (через docker compose run)
# ------------------------------------------------------------------------------
attack-normal:
	@echo -e "$(GREEN)👤 Запуск нормального трафика (30 сек)...$(NC)"
	$(DOCKER_COMPOSE) run --rm attack-generator python cli.py normal --duration 30

attack-flood:
	@echo -e "$(RED)🔥 Запуск HTTP Flood (15 сек)...$(NC)"
	$(DOCKER_COMPOSE) run --rm attack-generator python cli.py http-flood --duration 15

attack-brute:
	@echo -e "$(RED)🔨 Запуск Brute-force (200 попыток)...$(NC)"
	$(DOCKER_COMPOSE) run --rm attack-generator python cli.py brute-force --attempts 200

attack-likes:
	@echo -e "$(RED)❤️  Запуск Like flood (500 лайков)...$(NC)"
	$(DOCKER_COMPOSE) run --rm attack-generator python cli.py like-flood --count 500

attack-slowloris:
	@echo -e "$(RED)🐌 Запуск Slowloris (30 сек, 100 соединений)...$(NC)"
	$(DOCKER_COMPOSE) run --rm attack-generator python cli.py slowloris --duration 30 --connections 100

# ------------------------------------------------------------------------------
# Отладка
# ------------------------------------------------------------------------------
shell:
	$(DOCKER_COMPOSE) exec target-site bash

psql:
	$(DOCKER_COMPOSE) exec postgres psql -U social -d social

admin:
	@echo -e "$(GREEN)👑 Выдаю админа @$(ADMIN_USER)...$(NC)"
	$(DOCKER_COMPOSE) exec target-site python make_admin.py $(ADMIN_USER)
