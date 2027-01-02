{{/*
Expand the name of the chart.
*/}}
{{- define "openstack-cinder-provider-kog.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "openstack-cinder-provider-kog.fullname" -}}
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
Chart label.
*/}}
{{- define "openstack-cinder-provider-kog.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels.
*/}}
{{- define "openstack-cinder-provider-kog.labels" -}}
helm.sh/chart: {{ include "openstack-cinder-provider-kog.chart" . }}
{{ include "openstack-cinder-provider-kog.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels.
*/}}
{{- define "openstack-cinder-provider-kog.selectorLabels" -}}
app.kubernetes.io/name: {{ include "openstack-cinder-provider-kog.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Auth-bridge resource name.
*/}}
{{- define "openstack-cinder-provider-kog.authBridgeName" -}}
{{- printf "%s-auth-bridge" (include "openstack-cinder-provider-kog.fullname" .) | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
In-cluster URL the generated controller calls instead of Cinder. It is the
OpenAPI document's servers[0].url. The auth-bridge listens here, adds a fresh
X-Auth-Token and forwards to the catalog's block-storage endpoint (or to
.Values.authBridge.upstreamEndpoint when set).
*/}}
{{- define "openstack-cinder-provider-kog.authBridgeUrl" -}}
http://{{ include "openstack-cinder-provider-kog.authBridgeName" . }}.{{ .Release.Namespace }}.svc.cluster.local:{{ .Values.authBridge.service.port }}
{{- end -}}

{{- /* The optional header parameter of every writing call (create, update, delete), included by the OpenAPI documents in assets/.
       It becomes the field spec.X-Openstack-Request-Id of each kind. Reads do not declare it, so they never carry it. */}}
{{- define "openstack-cinder-provider-kog.requestIdParameter" -}}
- name: X-Openstack-Request-Id
  in: header
  required: false
  description: |
    Optional. The global request id OpenStack writes into its own log and audit records for the calls that create, change
    and delete this resource; the periodic reads do not carry it. It is a label for finding records, not a proof of who asked.
    Set it when you create the object: added or changed later it is never sent, and the object is not Ready until the change
    is taken back.
  schema:
    type: string
    pattern: '^req-[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
{{- end }}

{{/*
"true" unless authBridge.callerToken.required is exactly false. A missing or null value counts as required.
*/}}
{{- define "openstack-cinder-provider-kog.callerTokenRequired" -}}
{{- $ct := .Values.authBridge.callerToken | default dict -}}
{{- if ne (toString (get $ct "required")) "false" -}}true{{- end -}}
{{- end }}

{{/*
"true" when the chart makes the caller token's Secret: the token is required and create is not exactly false.
*/}}
{{- define "openstack-cinder-provider-kog.callerTokenCreate" -}}
{{- $ct := .Values.authBridge.callerToken | default dict -}}
{{- if and (include "openstack-cinder-provider-kog.callerTokenRequired" .) (ne (toString (get $ct "create")) "false") -}}true{{- end -}}
{{- end }}

{{/*
The Secret with the accepted caller tokens, in the release's namespace. Its default name follows the credentials Secret, which is
known before an install or an upgrade, so the Secret can be there first.
A name of more than 240 characters is cut and gets a hash of the whole, so that two long names stay two.
*/}}
{{- define "openstack-cinder-provider-kog.callerTokenSecret" -}}
{{- $c := .Values.authBridge.cloudsSecret -}}
{{- get (.Values.authBridge.callerToken | default dict) "secretName" | default (printf "%s-caller-token" (ternary (printf "%s-%s" ($c | trunc 231 | trimAll "-.") ($c | sha256sum | trunc 8)) $c (gt (len $c) 240))) -}}
{{- end }}

{{/*
The ServiceAccount, Role and RoleBinding that make this Secret, and the beginning of the Job's name.
*/}}
{{- define "openstack-cinder-provider-kog.callerTokenJobName" -}}
{{- printf "%s-token" (include "openstack-cinder-provider-kog.authBridgeName" . | trunc 48 | trimSuffix "-") -}}
{{- end }}
