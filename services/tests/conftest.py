"""Общие настройки pytest для тестов сервисов."""

import sys
from pathlib import Path

SERVICES_DIR = Path(__file__).resolve().parents[1]

# Чтобы тесты могли импортировать `app.features` из detection-service.
DETECTION_SERVICE_DIR = SERVICES_DIR / "detection-service"
if str(DETECTION_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTION_SERVICE_DIR))
