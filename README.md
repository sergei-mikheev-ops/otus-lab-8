# otus/lab_8 - ДЗ-8: мониторинг Prometheus + Grafana

Домашнее задание №8 курса OTUS «DevOps. Профессиональный уровень»:
сбор, агрегация и визуализация метрик приложения и инфраструктуры
в Prometheus и Grafana.

Документы плана и решений - в родительской папке (`ДЗ_8/`):
`DZ8_requirements_and_plan_v1.0.md`, `DZ8_decisions_v1.0.md`,
`DZ8_stage0_runbook.md`.

## Текущее состояние

Этап 1 (мониторинг) завершён: kube-prometheus-stack 96.3.0 развёрнут в
namespace `monitoring` через pipeline (#103), Targets - все up, Alertmanager
отключён (D4), PVC prometheus 8Gi + grafana 2Gi на ceph-block.

Этап 2 завершён (pipeline #104 success после retry): приложение в namespace
`api` (решение D6), образы собираются пайплайном, PVC `ipcalc-data` Bound
(ceph-block), UI/API через Ingress 192.168.102.20, `/metrics` отвечает.
Инструментация api - метрики Prometheus (RED):

- `ipcalc_http_requests_total{handler,method,status}` - счётчик запросов;
- `ipcalc_http_request_duration_seconds{handler,method}` - гистограмма
  задержек;
- `/metrics` на том же порту 8080 (именованный порт `http` - на него будет
  ссылаться ServiceMonitor задания 1); multiprocess-режим prometheus_client
  (`PROMETHEUS_MULTIPROC_DIR=/tmp/prom`, emptyDir) - корректен при любом
  числе воркеров gunicorn; служебные `/healthz` и `/metrics` исключены из
  счётчика;
- метка `service` намеренно НЕ задаётся в приложении - её добавляет слой
  мониторинга: оператор проставляет её из имени Service, а ServiceMonitor
  задания 1 извлекает то же значение регуляркой из имени пода (relabeling);
  в приложении метка не задаётся - чтобы избежать конфликта;
- ограничения размещения ДЗ-6 (nodeSelector k8s-cp-1) сняты - воркеры
  освобождены (Vault демонтирован, requests Rook снижены в ДЗ-7).

Генератор трафика: `manifests/traffic-generator.yaml` (ConfigMap + Job,
смешанные валидные/ошибочные запросы, ~55 минут) - применяется вручную
после деплоя (gate этапа 2: метрики видны в Prometheus).

Этап 3 (задание 2) завершён: recording rules RED в PrometheusRule
`ipcalc-red` (ns `api`): `ipcalc:http_requests:rate5m`,
`ipcalc:http_errors:percent5m` (4xx+5xx, в процентах),
`ipcalc:http_request_duration_seconds:p955m`. Проверено promtool v3.17.0
(check rules + test rules на синтетике - SUCCESS); в Prometheus группа
health=ok, метрики считаются на живом трафике. Файлы:
`monitoring/prometheusrule-ipcalc-red{.yaml,.rules.yaml,-test.yml}`.

Этап 4 (задание 1) завершён: ServiceMonitor `ipcalc-api`
(`manifests/servicemonitor-ipcalc.yaml`) с relabelings - `tier=backend`
(константа) и `service` из имени пода регуляркой
`'^(.+?)-[a-z0-9]+-[a-z0-9]+$'`. Проверено: Targets up с метками
`tier`/`service`, метрики с `tier="backend"`. PodMonitor не нужен (у web
нет эндпоинта метрик). Минимальный ServiceMonitor этапа 2 заменён этим объектом
(in-place, то же имя k8s).

Этап 5 (задание 3) завершён: Grafana-дашборд `dz8-ipcalc-red-disk`
("ipcalc: RED + прогноз диска") - как код:
`monitoring/grafana-dashboard-ipcalc.json` + ConfigMap
`monitoring/grafana-dashboard-ipcalc-configmap.yaml` (метка
`grafana_dashboard: "1"`, sidecar searchNamespace=ALL загружает его в
Grafana; allowUiUpdates=false - дашборд только из кода). Элементы:
- chained variables Namespace -> Service -> Instance (каскад label_values
  по `up{job="ipcalc-api"}`, multi + All);
- панели Rate/Errors/Duration - recording rules этапа 3 + raw-панель по
  instance (использует все три переменные);
- аннотация деплоев: `changes(kube_deployment_status_observed_generation{
  namespace=~"$namespace"}[10m]) > 0`;
- панель диска: `predict_linear(node_filesystem_avail_bytes{fstype="ext4"}
  [6h], 7*24*3600)` + порог 0.

Все запросы проверены в Prometheus (переменные/панели/аннотация), дашборд
принят Grafana 13.4.0 (API: 6 панелей, 3 переменные, 2 аннотации).

Далее - этап 6: отчёт и репозиторий; чек-лист раздела 7 плана; скриншоты
(дашборд, каскад переменных, аннотации после повторного деплоя, прогноз
диска) - фиксируются владельцем стенда в UI Grafana.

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
monitoring/              # values стека мониторинга + PrometheusRule RED
                         # (манифест, извлечение для promtool, unit-тесты)
services/api/            # API: Flask + gunicorn + prometheus_client (RED)
services/web/            # WebUI: nginx + Leaflet, прокси /api/ -> ipcalc-api
manifests/               # ServiceMonitor задания 1 + генератор трафика
tools/                   # helm-тарбол для джобов
.gitlab-ci.yml           # pipeline
```

Секреты (KUBECONFIG, GRAFANA_ADMIN_PASSWORD, IPCALC_IPINFO_TOKEN,
REGISTRY_DEPLOY_USER/TOKEN) - переменные проекта GitLab (masked/protected
или File), в репозиторий не вносятся.