# ==============================================================================
# Makefile для проекта MiniLink IDS
# ==============================================================================

# Переменные
DOCKER_COMPOSE = docker compose
ML_DIR = services/ml
VENV = $(ML_DIR)/venv
PYTHON = $(VENV)/bin/python
PIP = $(VENV)/bin/pip

# Цвета для вывода
GREEN  = \033[0;32m
YELLOW = \033[0;33m
RED    = \033[0;31m
NC     = \033[0m # No Color

.PHONY: help build up down restart logs ps seed clean test ml-setup ml-prepare ml-train ml-train-multi

# ------------------------------------------------------------------------------
# Помощь
# ------------------------------------------------------------------------------
help:
	@echo -e "$(GREEN)Доступные команды:$(NC)"
	@echo -e "  $(YELLOW)make build$(NC)          - Собрать все Docker-образы"
	@echo -e "  $(YELLOW)make up$(NC)             - Запустить все контейнеры (в фоне)"
	@echo -e "  $(YELLOW)make down$(NC)           - Остановить и удалить контейнеры"
	@echo -e "  $(YELLOW)make restart$(NC)        - Перезапустить контейнеры"
	@echo -e "  $(YELLOW)make logs$(NC)           - Показать логи всех сервисов"
	@echo -e "  $(YELLOW)make ps$(NC)             - Показать статус контейнеров"
	@echo -e "  $(YELLOW)make seed$(NC)           - Наполнить БД тестовыми данными"
	@echo -e "  $(YELLOW)make clean$(NC)          - Полностью удалить контейнеры и volumes"
	@echo -e ""
	@echo -e "$(GREEN)ML-команды:$(NC)"
	@echo -e "  $(YELLOW)make ml-setup$(NC)       - Создать venv и установить зависимости"
	@echo -e "  $(YELLOW)make ml-prepare$(NC)     - Очистить и подготовить данные CIC-IDS"
	@echo -e "  $(YELLOW)make ml-train$(NC)       - Обучить бинарные модели (RF, LGBM, CatBoost)"
	@echo -e "  $(YELLOW)make ml-train-multi$(NC) - Обучить многоклассовую модель"
	@echo -e ""
	@echo -e "$(GREEN)Атаки:$(NC)"
	@echo -e "  $(YELLOW)make attack-normal$(NC)  - Запустить нормальный трафик"
	@echo -e "  $(YELLOW)make attack-flood$(NC)   - Запустить HTTP Flood"
	@echo -e "  $(YELLOW)make attack-brute$(NC)   - Запустить Brute-force"

# ------------------------------------------------------------------------------
# Docker Compose
# ------------------------------------------------------------------------------
build:
	@echo -e "$(GREEN)🔨 Сборка Docker-образов...$(NC)"
	$(DOCKER_COMPOSE) build

up:
	@echo -e "$(GREEN)🚀 Запуск контейнеров...$(NC)"
	$(DOCKER_COMPOSE) up -d
	@echo -e "$(GREEN)✅ Готово. Сайт: http://localhost:8000$(NC)"

down:
	@echo -e "$(YELLOW)🛑 Остановка контейнеров...$(NC)"
	$(DOCKER_COMPOSE) down

restart: down up

logs:
	$(DOCKER_COMPOSE) logs -f

ps:
	$(DOCKER_COMPOSE) ps

seed:
	@echo -e "$(GREEN)🌱 Наполнение БД тестовыми данными...$(NC)"
	$(DOCKER_COMPOSE) exec target-site python seed.py

clean:
	@echo -e "$(RED)🧹 Полная очистка (контейнеры + volumes)...$(NC)"
	$(DOCKER_COMPOSE) down -v --remove-orphans
	@echo -e "$(GREEN)✅ Очищено.$(NC)"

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
