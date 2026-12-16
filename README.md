# otus/lab_8 — ДЗ-8: мониторинг Prometheus + Grafana

Домашнее задание №8 курса OTUS «DevOps. Профессиональный уровень»:
сбор, агрегация и визуализация метрик приложения в Prometheus и Grafana.

Документы плана и решений — в родительской папке (`ДЗ_8/`):
`DZ8_requirements_and_plan_v1.0.md`, `DZ8_decisions_v1.0.md`,
`DZ8_stage0_runbook.md`.

## Текущее состояние (этап 0)

`.gitlab-ci.yml` содержит временные тестовые джобы для проверки раннера
lab_8 (связка проект↔раннер, теги `dind`, `privileged` для dind-сборки).
После проверки джобы будут заменены/дополнены пайплайном установки
мониторинга (этап 1) и пайплайном приложения (этап 2).

## Целевая структура репозитория (этапы 1–2)

```
charts/            # закреплённые helm-чарты: kube-prometheus-stack, ipcalc
monitoring/        # values стека, ServiceMonitor, PrometheusRule,
                   # ConfigMap дашборда Grafana (как код)
services/api/      # код приложения (перенос из lab_6 + инструментирование
services/web/      #   prometheus_client, multiprocess для gunicorn)
tools/             # helm-тарболы и утилиты для джобов (паттерн ДЗ-6)
.gitlab-ci.yml     # lint -> test -> build -> deploy (+ мониторинг)
```

Секреты (PAT, токены, kubeconfig) в репозиторий не вносятся — правило
плана ДЗ-8; хранятся в `.secrets/` вне репозитория.