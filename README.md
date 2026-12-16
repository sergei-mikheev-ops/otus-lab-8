# otus/lab_8 — ДЗ-8: мониторинг Prometheus + Grafana

Домашнее задание №8 курса OTUS «DevOps. Профессиональный уровень»:
сбор, агрегация и визуализация метрик приложения в Prometheus и Grafana.

Документы плана и решений — в родительской папке (`ДЗ_8/`):
`DZ8_requirements_and_plan_v1.0.md`, `DZ8_decisions_v1.0.md`,
`DZ8_stage0_runbook.md`.

## Текущее состояние (этап 1)

`.gitlab-ci.yml` — установка стека мониторинга: `chart-lint` (sha256 + helm
lint + offline-рендер + контроль решений D3/D4) -> `monitoring-deploy`
(Secret grafana-admin из masked-переменной + `helm upgrade --install
--atomic`) -> `monitoring-verify` (поды и CR-ы). Тестовые джобы раннера
(этап 0) отработали свою роль — pipeline #99: обе success.

Закреплено в репозитории (внешние helm-репозитории недоступны):

- `charts/kube-prometheus-stack-96.3.0.tgz` — все зависимости уже внутри;
- `tools/helm-v3.22.2-linux-amd64.tar.gz`;
- sha256 — `charts/SHA256SUMS.txt`.

Секреты (KUBECONFIG, GRAFANA_ADMIN_PASSWORD) — переменные проекта GitLab
(masked/protected), в репозиторий не вносятся.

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