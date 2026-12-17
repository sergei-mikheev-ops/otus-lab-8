{{/*
Имя chart-а (с учётом override).
*/}}
{{- define "ipcalc.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Полное имя ресурсов (release-aware, как в standard helm create).
При release-имени "ipcalc" даёт "ipcalc" — от этого зависят имена
Deployment'ов (ipcalc-api / ipcalc-web), на которые ссылается nginx.
*/}}
{{- define "ipcalc.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Общие labels.
*/}}
{{- define "ipcalc.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | quote }}
{{ include "ipcalc.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels (стабильны между версиями chart-а).
*/}}
{{- define "ipcalc.selectorLabels" -}}
app.kubernetes.io/name: {{ include "ipcalc.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}