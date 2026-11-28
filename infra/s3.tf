# S3: upload page bucket and documents bucket.

# -----------------------------------------------------------------------------
# Upload page bucket
# -----------------------------------------------------------------------------

module "website_bucket" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "~> 5.18"

  bucket_prefix = "${local.name}-website-"
  force_destroy = true

  block_public_acls                     = true
  block_public_policy                   = true
  ignore_public_acls                    = true
  restrict_public_buckets               = true
  control_object_ownership              = true
  object_ownership                      = "BucketOwnerEnforced"
  attach_deny_insecure_transport_policy = true

  # Read access for this distribution only (OAC).
  attach_policy = true
  policy        = data.aws_iam_policy_document.website_bucket.json

  server_side_encryption_configuration = {
    rule = {
      apply_server_side_encryption_by_default = {
        sse_algorithm = "AES256"
      }
    }
  }
}

data "aws_iam_policy_document" "website_bucket" {
  statement {
    sid       = "AllowCloudFrontRead"
    actions   = ["s3:GetObject"]
    resources = ["${module.website_bucket.s3_bucket_arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [module.website_cdn.cloudfront_distribution_arn]
    }
  }
}

# no-cache so CloudFront revalidates. Page changes show right after apply.
resource "aws_s3_object" "website_index" {
  bucket        = module.website_bucket.s3_bucket_id
  key           = "index.html"
  source        = "${local.website_dir}/index.html"
  etag          = filemd5("${local.website_dir}/index.html")
  content_type  = "text/html; charset=utf-8"
  cache_control = "no-cache"
}

# Dropdown options for the page, built from the document type files.
resource "aws_s3_object" "website_document_types" {
  bucket = module.website_bucket.s3_bucket_id
  key    = "document-types.json"
  content = jsonencode([
    for id, type in local.document_types : { id = id, name = type.name }
  ])
  content_type  = "application/json"
  cache_control = "no-cache"
}

# -----------------------------------------------------------------------------
# Documents bucket
# -----------------------------------------------------------------------------

module "documents_bucket" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "~> 5.18"

  bucket_prefix = "${local.name}-documents-"
  force_destroy = var.force_destroy_bucket

  # Private, SSE-KMS (kms.tf), TLS only.
  block_public_acls                     = true
  block_public_policy                   = true
  ignore_public_acls                    = true
  restrict_public_buckets               = true
  control_object_ownership              = true
  object_ownership                      = "BucketOwnerEnforced"
  attach_deny_insecure_transport_policy = true

  server_side_encryption_configuration = {
    rule = {
      apply_server_side_encryption_by_default = {
        sse_algorithm     = "aws:kms"
        kms_master_key_id = module.kms.key_arn
      }
      bucket_key_enabled = true # fewer KMS calls, lower cost
    }
  }

  versioning = {
    enabled = true
  }

  # Demo data is patient-like. Expire it.
  lifecycle_rule = [
    {
      id      = "expire-demo-documents"
      enabled = true
      filter  = {}
      expiration = {
        days = 30
      }
      noncurrent_version_expiration = {
        days = 7
      }
      abort_incomplete_multipart_upload_days = 1
    }
  ]
}

# CORS for the browser PUT to the presigned URL. Kept outside the module since
# the allowed origin is the CloudFront domain.
resource "aws_s3_bucket_cors_configuration" "documents_bucket" {
  bucket = module.documents_bucket.s3_bucket_id

  cors_rule {
    allowed_methods = ["PUT"]
    allowed_origins = [local.website_url]
    allowed_headers = ["content-type"]
    max_age_seconds = 3000
  }
}

# New objects under uploads/ -> intake queue.
module "documents_bucket_notification" {
  source  = "terraform-aws-modules/s3-bucket/aws//modules/notification"
  version = "~> 5.18"

  bucket = module.documents_bucket.s3_bucket_id

  sqs_notifications = {
    intake = {
      queue_arn     = module.intake_queue.queue_arn
      queue_id      = module.intake_queue.queue_id
      events        = ["s3:ObjectCreated:*"]
      filter_prefix = local.upload_prefix
    }
  }
}
