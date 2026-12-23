# The SPA on S3 + CloudFront (issue #582, docs/decisions.md §278).
#
# The API stays on the VM (compute.tf, decisions §254); only the static build
# moves. A web server on the VM serving files the deploy rebuilds in place is
# what took the site down on the first release deploy (#579): an upload
# followed by an invalidation never has an empty moment, keeps the previous
# build's files, and puts TLS for every tenant host on one certificate with no
# per-host step.
#
# Nothing here changes DNS by itself. The apex and the tenant wildcard move to
# this distribution only when var.frontend_on_cloudfront is true (compute.tf §
# DNS), so the stack can be applied and tested on its *.cloudfront.net name
# first, and rolling back is flipping the variable.
#
# Region: the certificate, the CloudFront metrics and the log-delivery source
# all live in us-east-1, and the alarms below publish to the alerts topic, which
# must be in the same region — so the stack refuses any other aws_region.

locals {
  # Globally unique without a hand-picked suffix; the account id is resolved at
  # plan time and never written into this public repo.
  frontend_bucket_name = "${var.project}-frontend-${var.environment}-${data.aws_caller_identity.current.account_id}"
}

# ── Bucket ───────────────────────────────────────────────────────────────────

resource "aws_s3_bucket" "frontend" {
  bucket = local.frontend_bucket_name

  tags = {
    Name    = local.frontend_bucket_name
    purpose = "spa"
  }

  lifecycle {
    precondition {
      condition     = var.aws_region == "us-east-1"
      error_message = "frontend.tf assumes aws_region us-east-1: CloudFront's certificate, metrics and log-delivery source are there, and its alarms must publish to an SNS topic in the same region."
    }
  }
}

# Versioned, so a bad publish can be rolled back by restoring prior object
# versions (deploy/README.md § Frontend rollback).
resource "aws_s3_bucket_versioning" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  versioning_configuration {
    status = "Enabled"
  }
}

# SSE-S3, not the app CMK: the build is public by definition, and reading a
# CMK-encrypted object through OAC needs a CloudFront grant in the key policy —
# key-policy surface spent on files every visitor downloads.
#trivy:ignore:AVD-AWS-0132
resource "aws_s3_bucket_server_side_encryption_configuration" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket                  = aws_s3_bucket.frontend.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_logging" "frontend" {
  bucket        = aws_s3_bucket.frontend.id
  target_bucket = aws_s3_bucket.access_logs.id
  target_prefix = "frontend/"
}

# A publish never deletes the files a previous build's open pages still load
# (deploy/publish-frontend.sh); this only stops replaced and pruned versions
# from accumulating forever. 90 days is the rollback horizon.
resource "aws_s3_bucket_lifecycle_configuration" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    id     = "expire-replaced-versions"
    status = "Enabled"
    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

# CloudFront is the only reader, through Origin Access Control, and only this
# distribution. ListBucket is granted alongside GetObject so a missing key is a
# 404: without it S3 answers 403, and a missing asset would look like an
# authorization fault.
data "aws_iam_policy_document" "frontend_bucket" {
  statement {
    sid       = "CloudFrontReadsTheBuild"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.frontend.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.frontend.arn]
    }
  }

  statement {
    sid       = "CloudFrontSeesMissingKeysAs404"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.frontend.arn]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.frontend.arn]
    }
  }

  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]

    resources = [
      aws_s3_bucket.frontend.arn,
      "${aws_s3_bucket.frontend.arn}/*",
    ]

    principals {
      type        = "AWS"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  policy = data.aws_iam_policy_document.frontend_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.frontend]
}

# ── Distribution ─────────────────────────────────────────────────────────────

resource "aws_cloudfront_origin_access_control" "frontend" {
  name                              = "${var.project}-${var.environment}-frontend"
  description                       = "CloudFront reads the SPA bucket; nothing else can."
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# File → itself. On the apex: public page → its prerendered .html, an app route
# the apex serves → /index.html, anything else → a real 404 (decisions §711).
# On every other host: route → /index.html. Why not 403/404 custom error
# responses: those would also turn a genuinely missing asset into a 200 HTML
# page. The rules are in the file, tested by
# frontend/src/lib/deploy/spaRouter.test.ts; the apex is substituted here,
# because a CloudFront Function has no variables of its own.
resource "aws_cloudfront_function" "spa_router" {
  name    = "${var.project}-${var.environment}-spa-router"
  runtime = "cloudfront-js-2.0"
  comment = "Public pages and real 404s on the apex; the SPA for app routes."
  publish = true
  code    = replace(file("${path.module}/cloudfront/spa-router.js"), "__APEX_HOST__", lower(var.domain_name))
}

# The publish sets Cache-Control per object (immutable for hashed assets,
# no-cache for index.html and _app/version.json), and this policy honours it.
# The managed CachingOptimized policy is not used because its 1-second minimum
# TTL would override no-cache. Nothing varies by cookie, header or query string:
# S3 ignores all three, and a route's query string is client state.
resource "aws_cloudfront_cache_policy" "frontend" {
  name        = "${var.project}-${var.environment}-frontend"
  comment     = "Honour the object's Cache-Control; brotli + gzip."
  min_ttl     = 0
  default_ttl = 300
  max_ttl     = 31536000

  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_brotli = true
    enable_accept_encoding_gzip   = true

    cookies_config {
      cookie_behavior = "none"
    }
    headers_config {
      header_behavior = "none"
    }
    query_strings_config {
      query_string_behavior = "none"
    }
  }
}

# The headers Caddy's (spa) snippet set while the VM served the SPA (the
# snippet went in docs/decisions.md §364; the policy's `comment` keeps the old
# wording rather than modify the policy in place). Vanity hosts get them too:
# their Caddy block proxies the SPA from here and passes headers through.
# Still no CSP: SvelteKit's hydration uses inline scripts.
resource "aws_cloudfront_response_headers_policy" "frontend" {
  name    = "${var.project}-${var.environment}-frontend"
  comment = "The SPA's security headers, as Caddy served them."

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      preload                    = false
      override                   = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
  }
}

# No WAF: about $5+/month before a single rule, in front of files that are
# public anyway — the API, which has something to protect, is not behind this
# distribution. Access logs go through CloudWatch log delivery below, not the
# legacy logging_config block, which needs bucket ACLs the access-logs bucket
# deliberately disables (BucketOwnerEnforced).
#trivy:ignore:AVD-AWS-0010
#trivy:ignore:AVD-AWS-0011
resource "aws_cloudfront_distribution" "frontend" {
  enabled             = true
  comment             = "${var.project} ${var.environment} SPA"
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  price_class         = "PriceClass_100"
  default_root_object = "index.html"

  # The apex and every tenant (<slug>.<domain>). api.<domain> is an explicit
  # Route 53 record on the VM, so it never reaches this distribution.
  aliases = [var.domain_name, "*.${var.domain_name}"]

  origin {
    origin_id                = "spa"
    domain_name              = aws_s3_bucket.frontend.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.frontend.id
  }

  default_cache_behavior {
    target_origin_id           = "spa"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = aws_cloudfront_cache_policy.frontend.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.frontend.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa_router.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.platform.certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }
}

# ── Access logs ──────────────────────────────────────────────────────────────
#
# CloudFront standard logging (v2): CloudWatch log delivery writes to the
# access-logs bucket under cloudfront/, granted by that bucket's policy
# (s3.tf). The source must be created in us-east-1.

resource "aws_cloudwatch_log_delivery_source" "frontend" {
  provider     = aws.us_east_1
  name         = "${var.project}-${var.environment}-frontend"
  log_type     = "ACCESS_LOGS"
  resource_arn = aws_cloudfront_distribution.frontend.arn
}

resource "aws_cloudwatch_log_delivery_destination" "frontend" {
  provider      = aws.us_east_1
  name          = "${var.project}-${var.environment}-frontend-logs"
  output_format = "json"

  delivery_destination_configuration {
    destination_resource_arn = "${aws_s3_bucket.access_logs.arn}/cloudfront"
  }
}

resource "aws_cloudwatch_log_delivery" "frontend" {
  provider                 = aws.us_east_1
  delivery_source_name     = aws_cloudwatch_log_delivery_source.frontend.name
  delivery_destination_arn = aws_cloudwatch_log_delivery_destination.frontend.arn

  depends_on = [aws_s3_bucket_policy.access_logs_delivery]
}

# ── Alarms ───────────────────────────────────────────────────────────────────
#
# CloudFront publishes its metrics in us-east-1 only, with Region = "Global".

resource "aws_cloudwatch_metric_alarm" "frontend_5xx" {
  alarm_name          = "${var.project}-${var.environment}-frontend-5xx"
  alarm_description   = "More than 5% of SPA requests failed with a 5xx for 10 minutes — S3 or CloudFront is failing to serve the build."
  namespace           = "AWS/CloudFront"
  metric_name         = "5xxErrorRate"
  dimensions          = { DistributionId = aws_cloudfront_distribution.frontend.id, Region = "Global" }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# ── Missing-asset alarm ──────────────────────────────────────────────────────
#
# What it exists to catch is a publish that left a referenced file out: a
# page that loads asks for /_app/immutable/<hash>.js chunks the bucket does not
# have, and S3 answers 404 (the bucket policy grants CloudFront s3:ListBucket
# for exactly that). It counts 404s whose path is under /_app/ and nothing
# else (docs/decisions.md §894).
#
# Why not CloudFront's distribution-wide 404ErrorRate, which this replaced:
# since §711 the router answers any unknown path on the APEX with a 404 of its
# own, so a crawler working through a stale index or a scanner probing the apex
# for paths it does not have raised that rate with no publish having gone
# wrong. The rate could not tell the two apart; the access log can, because it
# names the path. Before that, the 4xx rate was wrong for the same reason one
# step earlier: on 2026-10-31 a scanner POSTing WordPress and login paths, every
# one a 403 (the distribution allows only GET and HEAD), fired it for ten
# minutes with no deploy and every real request a 200.
#
# So the distribution's access logs also go to a CloudWatch Logs group, beside
# the S3 copy above: a second delivery from the same source (CloudFront allows
# one delivery source per distribution and several deliveries from it). The
# group keeps only the fields the alarm and a reader of it need: no client
# IP, user agent, query string or cookie, so it is not a second copy of who
# visited. The S3 copy keeps every field, as before.
#
# The group's name has no slashes: CloudFront's guide limits a CloudWatch
# Logs destination's log group name to [\w-]. Kept 14 days like the API log
# (api_logs.tf): enough to read back the incident behind an alarm. Encrypted
# under the app key, whose policy lets CloudWatch Logs use it for this group
# alone (kms.tf).
#
# Cost, at list price (re-check the CloudWatch pricing page before relying on
# it): vended logs delivered to CloudWatch Logs are billed per GB ingested
# ($0.50/GB in the first tier). A trimmed JSON line is about 300 bytes, so a
# million requests a month is about 0.3 GB, roughly $0.15, plus one standard
# alarm ($0.10). The monitoring subscription the old alarm needed (up to
# ~$2.40/month) is gone with it.

locals {
  frontend_access_log_group_name = "${var.project}-${var.environment}-frontend-access"
  frontend_access_log_group_arn  = "arn:aws:logs:us-east-1:${data.aws_caller_identity.current.account_id}:log-group:${local.frontend_access_log_group_name}"
}

resource "aws_cloudwatch_log_group" "frontend_access" {
  provider          = aws.us_east_1
  name              = local.frontend_access_log_group_name
  retention_in_days = 14
  kms_key_id        = aws_kms_key.app.arn
}

# Log delivery writes as delivery.logs.amazonaws.com, which needs this grant on
# the group. AWS would create the same policy itself at CreateDelivery if the
# applying principal may PutResourcePolicy; declaring it keeps it in
# Terraform's hands and in review. The shape is AWS's own (CloudWatch Logs
# guide, "Logs sent to CloudWatch Logs"), scoped to this one group.
data "aws_iam_policy_document" "frontend_access_delivery" {
  statement {
    sid       = "AWSLogDeliveryWrite"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.frontend_access_log_group_arn}:log-stream:*"]

    principals {
      type        = "Service"
      identifiers = ["delivery.logs.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:logs:us-east-1:${data.aws_caller_identity.current.account_id}:*"]
    }
  }
}

resource "aws_cloudwatch_log_resource_policy" "frontend_access_delivery" {
  provider        = aws.us_east_1
  resource_arn    = aws_cloudwatch_log_group.frontend_access.arn
  policy_document = data.aws_iam_policy_document.frontend_access_delivery.json
}

resource "aws_cloudwatch_log_delivery_destination" "frontend_cloudwatch" {
  provider      = aws.us_east_1
  name          = "${var.project}-${var.environment}-frontend-cwl"
  output_format = "json"

  delivery_destination_configuration {
    destination_resource_arn = aws_cloudwatch_log_group.frontend_access.arn
  }
}

resource "aws_cloudwatch_log_delivery" "frontend_cloudwatch" {
  provider                 = aws.us_east_1
  delivery_source_name     = aws_cloudwatch_log_delivery_source.frontend.name
  delivery_destination_arn = aws_cloudwatch_log_delivery_destination.frontend_cloudwatch.arn

  # What the metric filter reads (cs-uri-stem, sc-status), and what a person
  # answering the alarm needs to find the page and the release behind it: the
  # host, the referring page, and the request id CloudFront support asks for.
  record_fields = [
    "date",
    "time",
    "x-host-header",
    "cs-method",
    "cs-uri-stem",
    "sc-status",
    "cs(Referer)",
    "x-edge-result-type",
    "x-edge-request-id",
  ]

  # After the S3 delivery on the same source: CloudWatch Logs refuses a
  # second CreateDelivery on one source while another is in flight, and
  # Terraform would otherwise create the two in parallel.
  depends_on = [
    aws_cloudwatch_log_resource_policy.frontend_access_delivery,
    aws_cloudwatch_log_delivery.frontend,
  ]
}

# CloudFront's JSON output writes every value as a string (its guide's example
# log quotes even the numbers), so the status is compared as "404". The
# wildcard is a prefix match on the path. Property names with a hyphen are
# valid selectors as they are.
resource "aws_cloudwatch_log_metric_filter" "frontend_missing_asset" {
  provider       = aws.us_east_1
  name           = "${var.project}-${var.environment}-frontend-missing-asset"
  log_group_name = aws_cloudwatch_log_group.frontend_access.name
  pattern        = "{ ($.sc-status = \"404\") && ($.cs-uri-stem = \"/_app/*\") }"

  metric_transformation {
    namespace = "${var.project}/${var.environment}/frontend"
    name      = "MissingAsset404s"
    value     = "1"
    unit      = "Count"
  }
}

# One page load of a broken build asks for several chunks, so more than 5 in
# each of two 5-minute periods is a release missing files for whoever is using
# it, not one stale tab asking for a chunk a 30-day prune removed (deploy/
# publish-frontend.sh step 5).
#
# No ok_actions, as for the sweep alerts (api_logs.tf): the metric only exists
# while matching lines arrive, so the alarm returns to OK once they stop,
# whether the release was fixed or the visitors left; an "OK" email would read
# as fixed.
resource "aws_cloudwatch_metric_alarm" "frontend_missing_asset" {
  alarm_name          = "${var.project}-${var.environment}-frontend-missing-asset"
  alarm_description   = "More than 5 requests under /_app/ got a 404 in each of two 5-minute periods: a publish may have left assets out (deploy/README.md § Frontend rollback). Read the lines in CloudWatch Logs, group ${local.frontend_access_log_group_name}, for the paths and the pages asking for them. Unknown paths elsewhere on the apex are 404s by design (decisions §711) and do not count. infra/README.md § Frontend on CloudFront."
  namespace           = one(aws_cloudwatch_log_metric_filter.frontend_missing_asset.metric_transformation).namespace
  metric_name         = one(aws_cloudwatch_log_metric_filter.frontend_missing_asset.metric_transformation).name
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# ── Deploy-role permission ───────────────────────────────────────────────────
#
# The release workflow (.github/workflows/vm-deploy.yml) publishes the build
# with the same OIDC deploy role deploy.tf grants the VM deploy to. This adds
# the bucket and this one distribution, nothing else. GetObject is not granted:
# the publish lists, uploads and prunes, and never reads a file back.

data "aws_iam_policy_document" "deploy_frontend" {
  statement {
    sid       = "ListTheSpaBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.frontend.arn]
  }

  # AbortMultipartUpload: the CLI uploads anything over 8 MB in parts, and
  # cleans up a failed one with it.
  statement {
    sid       = "PublishAndPruneTheBuild"
    actions   = ["s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]
    resources = ["${aws_s3_bucket.frontend.arn}/*"]
  }

  statement {
    sid = "InvalidateThisDistribution"
    actions = [
      "cloudfront:CreateInvalidation",
      "cloudfront:GetInvalidation",
      "cloudfront:GetDistribution",
    ]
    resources = [aws_cloudfront_distribution.frontend.arn]
  }
}

resource "aws_iam_role_policy" "deploy_frontend" {
  name   = "frontend-publish"
  role   = data.aws_iam_role.deploy.name
  policy = data.aws_iam_policy_document.deploy_frontend.json
}
