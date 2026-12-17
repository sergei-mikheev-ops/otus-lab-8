# otus/lab_8 - ДЗ-8: мониторинг Prometheus + Grafana

Домашнее задание №8 курса OTUS «DevOps. Профессиональный уровень»:
сбор, агрегация и визуализация метрик приложения и инфраструктуры
в Prometheus и Grafana.

Документы плана и решений - в родительской папке (`ДЗ_8/`):
`DZ8_requirements_and_plan_v1.0.md`, `DZ8_decisions_v1.0.md`,
`DZ8_stage0_runbook.md`.

## Текущее состояние (этап 2)

Этап 1 (мониторинг) завершён: kube-prometheus-stack 96.3.0 развёрнут в
namespace `monitoring` через pipeline (#103), Targets - все up, Alertmanager
отключён (D4), PVC prometheus 8Gi + grafana 2Gi на ceph-block.

Этап 2: приложение переезжает в namespace `api` (решение D6) и
инструментируется метриками Prometheus (RED):

- `ipcalc_http_requests_total{handler,method,status}` - счётчик запросов;
- `ipcalc_http_request_duration_seconds{handler,method}` - гистограмма
  задержек;
- `/metrics` на том же порту 8080 (именованный порт `http` - на него будет
  ссылаться ServiceMonitor задания 1); multiprocess-режим prometheus_client
  (`PROMETHEUS_MULTIPROC_DIR=/tmp/prom`, emptyDir) - корректен при любом
  числе воркеров gunicorn; служебные `/healthz` и `/metrics` исключены из
  счётчика;
- метка `service` намеренно НЕ задаётся в приложении - её добавляет слой
  мониторинга (relabeling ServiceMonitor - задание 1), чтобы избежать
  конфликта меток;
- ограничения размещения ДЗ-6 (nodeSelector k8s-cp-1) сняты - воркеры
  освобождены (Vault демонтирован, requests Rook снижены в ДЗ-7).

Генератор трафика: `manifests/traffic-generator.yaml` (ConfigMap + Job,
смешанные валидные/ошибочные запросы, ~55 минут) - применяется вручную
после деплоя (gate этапа 2: метрики видны в Prometheus).

## Pipeline

`lint` (chart-lint, ipcalc-lint) -> `test` (unit-tests) -> `build` (dind,
идемпотентный: тег = `$CI_COMMIT_SHORT_SHA`, пропускает существующие) ->
`deploy` (monitoring-deploy, ipcalc-deploy) -> `verify` (monitoring-verify,
ipcalc-verify: rollout, PVC, UI/API через Ingress, /metrics, helm history).

## Структура репозитория

```
charts/                  # закреплённые helm-чарты: kube-prometheus-stack-96.3.0.tgz,
                         # ipcalc (Deployment x2, Service x2, Ingress, PVC)
charts/SHA256SUMS.txt    # sha256 чарта и helm-тарбола
monitoring/              # values стека мониторинга
services/api/            # API: Flask + gunicorn + prometheus_client (RED)
services/web/            # WebUI: nginx + Leaflet, прокси /api/ -> ipcalc-api
manifests/               # генератор трафика (ConfigMap + Job)
tools/                   # helm-тарбол для джобов
.gitlab-ci.yml           # pipeline
```

Секреты (KUBECONFIG, GRAFANA_ADMIN_PASSWORD, IPCALC_IPINFO_TOKEN,
REGISTRY_DEPLOY_USER/TOKEN) - переменные проекта GitLab (masked/protected
или File), в репозиторий не вносятся.