# The API container's log in CloudWatch Logs, and the alarms that read it
# (docs/decisions.md §604; §24 and §594 for what the sweeps log).
#
# A background sweep that stops making progress, or one with a case only a
# person can clear (an undelivered sub-processor notice), says so with an ERROR
# line in the API's log: `NOT MAKING PROGRESS` and `NEEDS ATTENTION`
# (backend/app/services/sweep_health.py). Before this file those lines stayed
# in Docker's json-file log on the VM, so an operator learned of either only by
# looking. Now the api service logs through Docker's `awslogs` driver
# (deploy/compose.prod.yml) into the group below; one metric filter per alert
# line counts it, and an alarm on each count emails the alerts topic.
#
# Why this and not a Synthetics canary polling GET /api/health/sweeps: that
# endpoint is admin-gated, so the canary would need a long-lived operator
# credential stored in AWS and kept valid past MFA and token expiry: a new
# secret whose only job is reading a status page. The driver signs with the
# VM's instance role, which already exists, so this adds no secret at all.
#
# Email, not the pager: a stuck sweep delays work (reminders, sync-backs,
# notices) without taking the service down, and the uptime checks page when
# customers are affected (monitoring.tf § Pager).
#
# What the shipped log holds: everything the API writes to stdout, which is
# what the VM's disk already held. uvicorn's access line per request (client IP,
# method, path with query: a list filter's search term can be a vendor name;
# the ERP OAuth callback's query is redacted, app/utils/access_log.py), and the
# app's own INFO lines, a few of which name a user's email (SSO linking, JIT
# provisioning, tenant provisioning). No bank, tax or card numbers (the PII
# invariant in CLAUDE.md). Encrypted under the app key and kept 14 days: long
# enough to read back an incident, short enough that the log is not a second
# copy of anyone's history. The audit trail is a separate store
# (services/audit_shipping), not this.
#
# Cost, at list price (re-check the CloudWatch pricing page before relying on
# it): ingestion $0.50/GB. The API writes roughly one access line every 10 s
# for its own healthcheck plus one per request, a few hundred MB a month at
# today's traffic, so well under $1, plus three standard alarms ($0.30). The
# punch-out return metrics read this group too (punchout_returns.tf).

locals {
  api_log_group_name = "/${var.project}/${var.environment}/api"
  api_log_group_arn  = "arn:aws:logs:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:log-group:${local.api_log_group_name}"

  # The alert lines, exactly as sweep_health.py logs them. A quoted term in a
  # CloudWatch Logs filter pattern matches that exact phrase anywhere in the
  # line. Keys become the metric and alarm names.
  sweep_alert_lines = {
    "not-making-progress" = {
      phrase = "NOT MAKING PROGRESS"
      metric = "SweepNotMakingProgress"
      what   = "A background sweep has failed run after run (FEOH_SWEEP_FAILURE_ALERT_STREAK in a row, and again at each multiple). The line names the sweep and its last error class"
    }
    "needs-attention" = {
      phrase = "NEEDS ATTENTION"
      metric = "SweepNeedsAttention"
      what   = "A background sweep has a case only a person can clear, such as a sub-processor notice it could not deliver. The line names the sweep and the counter"
    }
  }

  sweep_alert_namespace = "${var.project}/${var.environment}/sweeps"
}

resource "aws_cloudwatch_log_group" "api" {
  name              = local.api_log_group_name
  retention_in_days = 14
  kms_key_id        = aws_kms_key.app.arn
}

resource "aws_cloudwatch_log_metric_filter" "sweep_alert" {
  for_each = local.sweep_alert_lines

  name           = "${var.project}-${var.environment}-sweep-${each.key}"
  log_group_name = aws_cloudwatch_log_group.api.name
  pattern        = "\"${each.value.phrase}\""

  metric_transformation {
    namespace = local.sweep_alert_namespace
    name      = each.value.metric
    value     = "1"
    unit      = "Count"
  }
}

# One line is enough: the sweep already rate-limits itself (it logs on the
# first tick and then once per streak multiple), so every line is a real
# signal.
#
# No ok_actions. The metric only exists while lines arrive, so the alarm goes
# back to OK five minutes after the last one whether or not the sweep has
# recovered; an "OK" email would read as "fixed" when it is not. Recovery is
# read from GET /api/health/sweeps or the log.
resource "aws_cloudwatch_metric_alarm" "sweep_alert" {
  for_each = local.sweep_alert_lines

  alarm_name          = "${var.project}-${var.environment}-sweep-${each.key}"
  alarm_description   = "${each.value.what}. Read it in CloudWatch Logs, group ${local.api_log_group_name}, filter \"${each.value.phrase}\", or GET /api/health/sweeps as an admin. This alarm returns to OK on its own once the lines stop, which is not proof of recovery. infra/README.md § Sweep alerts."
  namespace           = local.sweep_alert_namespace
  metric_name         = each.value.metric
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.sweep_alert]
}

# The two alarms above are quiet both when every sweep is healthy and when no
# log arrives at all (the driver lost its grant, the VM is still on a compose
# file without it, the api container is down). Tell those apart: the API's own
# Docker healthcheck makes a request every 10 seconds and uvicorn logs each
# one, so a shipping pipeline that works never goes 15 minutes without an
# event. Missing data is breaching, as for the canary: a watch gone blind must
# not stay quiet.
resource "aws_cloudwatch_metric_alarm" "api_log_silent" {
  alarm_name          = "${var.project}-${var.environment}-api-log-silent"
  alarm_description   = "No API log line has reached ${local.api_log_group_name} for 15 minutes, so the alarms read from it (sweeps, punch-out returns) cannot fire. Check that the api container is running and that the VM's deploy carries the awslogs driver (deploy/compose.prod.yml); `docker compose logs api` on the VM still reads the local copy. infra/README.md § Sweep alerts."
  namespace           = "AWS/Logs"
  metric_name         = "IncomingLogEvents"
  dimensions          = { LogGroupName = aws_cloudwatch_log_group.api.name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
