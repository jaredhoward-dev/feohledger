# Dropped punch-out returns, counted by reason (docs/decisions.md §935, §913).
#
# A supplier returns a buyer's cart to a public route that answers the same
# silent 204 whether the cart was accepted or dropped, so a drop is visible only
# in the API's log (api_logs.tf): `punchout_return_dropped reason=<code>`
# (backend/app/api/catalogs.py). One metric filter per reason counts it.
#
# Which reasons alarm turns on who can cause them. The route checks the size,
# then the signature, then everything else, so:
#
#   - Anyone on the internet can cause `oversized_body` and `bad_signature`.
#     The first never alarms: a real cart is nowhere near the size cap. The
#     second does, because a supplier signing with the wrong secret, or not at
#     all, looks exactly like this; it takes three in a day, so one stray
#     request emails nobody. The log does not tell a missing signature from a
#     wrong one, and need not: a supplier who was never set up to sign is as
#     broken as one with the wrong secret.
#   - Every other reason needs a valid signature, so it is a real supplier's
#     cart. The four where the cart could not be matched to a session alarm on
#     the first: nobody else is told. `cart_refused` does not (the buyer reads
#     why on the session, and it is on the audit trail), nor does
#     `session_not_pending` (a second delivery of a cart already stored).
#
# The window is a day because buyers shop a few times a day, not a minute: a
# broken supplier fails slowly. It also bounds the noise. The alarm emails only
# when it goes into ALARM, so someone posting junk all day sends one email, not
# one every five minutes.
#
# A metric carries the reason in its name and nothing else: no dimension, no
# workspace, supplier or person.
#
# Cost, at list price (re-check the CloudWatch pricing page): up to 8 custom
# metrics at $0.30 a month, billed only for the hours they receive data (a
# reason nobody hits costs nothing), and 5 standard alarms at $0.10.

locals {
  # Exactly RETURN_DROP_REASONS in backend/app/api/catalogs.py;
  # backend/tests/test_punchout_return_alarms.py fails when the two differ.
  # `alarm_at` is how many in a day email the operator; null counts only.
  punchout_drop_reasons = {
    oversized_body = {
      metric   = "PunchoutReturnOversizedBody"
      alarm_at = null
      what     = null
    }
    bad_signature = {
      metric   = "PunchoutReturnBadSignature"
      alarm_at = 3
      what     = "Punch-out carts arrived with a missing or wrong signature. Either a supplier is not signing with the secret we gave them, and their buyers' carts are being lost, or a stranger is posting to the public return address. If the workspace is a real one, compare the supplier's secret with FEOH_PUNCHOUT_RETURN_SIGNING_SECRET"
    }
    unknown_tenant = {
      metric   = "PunchoutReturnUnknownTenant"
      alarm_at = 1
      what     = "A correctly signed punch-out cart was sent to a workspace that does not exist, so it was lost. The supplier has the wrong return address, or the workspace was closed"
    }
    no_buyer_cookie = {
      metric   = "PunchoutReturnNoBuyerCookie"
      alarm_at = 1
      what     = "A correctly signed punch-out cart named no BuyerCookie, so it could not be matched to a buyer and was lost. The supplier must send back the BuyerCookie from our setup request"
    }
    buyer_cookie_mismatch = {
      metric   = "PunchoutReturnBuyerCookieMismatch"
      alarm_at = 1
      what     = "A correctly signed punch-out cart named one BuyerCookie in its body and another in the return address, so it was lost. The supplier is mixing up two sessions"
    }
    unknown_session = {
      metric   = "PunchoutReturnUnknownSession"
      alarm_at = 1
      what     = "A correctly signed punch-out cart named a BuyerCookie that matches no session in its workspace, so it was lost. The supplier is changing the BuyerCookie or sending to another workspace's return address"
    }
    session_not_pending = {
      metric   = "PunchoutReturnSessionNotPending"
      alarm_at = null
      what     = null
    }
    cart_refused = {
      metric   = "PunchoutReturnCartRefused"
      alarm_at = null
      what     = null
    }
  }

  punchout_drop_alarms    = { for reason, r in local.punchout_drop_reasons : reason => r if r.alarm_at != null }
  punchout_drop_namespace = "${var.project}/${var.environment}/punchout"
}

# The phrase is a literal the access log cannot fake: a request path reaches
# that line percent-encoded, so it never contains the space.
resource "aws_cloudwatch_log_metric_filter" "punchout_drop" {
  for_each = local.punchout_drop_reasons

  name           = "${var.project}-${var.environment}-punchout-drop-${replace(each.key, "_", "-")}"
  log_group_name = aws_cloudwatch_log_group.api.name
  pattern        = "\"punchout_return_dropped reason=${each.key}\""

  metric_transformation {
    namespace = local.punchout_drop_namespace
    name      = each.value.metric
    value     = "1"
    unit      = "Count"
  }
}

# Email, not the pager: buyers can still raise the order by hand. No ok_actions,
# as for the sweep alerts (api_logs.tf): a quiet day is not a fixed supplier.
resource "aws_cloudwatch_metric_alarm" "punchout_drop" {
  for_each = local.punchout_drop_alarms

  alarm_name          = "${var.project}-${var.environment}-punchout-${replace(each.key, "_", "-")}"
  alarm_description   = "${each.value.what}. Read it in CloudWatch Logs, group ${local.api_log_group_name}, filter \"punchout_return_dropped reason=${each.key}\"; the access line for /api/catalogs/punchout/return/ next to it names the workspace and the sender's address. This alarm returns to OK on its own after a day without one, which is not proof of a fix. infra/README.md § Punch-out return alarms."
  namespace           = local.punchout_drop_namespace
  metric_name         = each.value.metric
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = each.value.alarm_at
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.punchout_drop]
}
