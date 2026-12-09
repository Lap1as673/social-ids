"""Устаревшая точка входа (оставлена для совместимости).

Раньше этот модуль обучал модель на несуществующих ``data/benign.csv`` и
``data/attack.csv`` с другим набором из 8 признаков и сохранял неиспользуемый
``model.pkl``. Сейчас единственный реальный пайплайн — ``train_cicids.py``
(CIC-IDS2018 -> ``models/*_cicids.pkl``), поэтому ``train.py`` просто
перенаправляет вызов, чтобы старые команды не падали и не вводили в
заблуждение.

Запуск: ``python train.py`` или ``python -m train``.
"""

from __future__ import annotations

from train_cicids import main

if __name__ == "__main__":
    main()
