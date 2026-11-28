# Customer managed key for everything that holds PHI: documents bucket,
# queues + DLQs, DynamoDB table, Lambda logs and env vars.
# Upload page bucket stays on SSE-S3 (public page, no PHI).

module "kms" {
  source  = "terraform-aws-modules/kms/aws"
  version = "~> 4.2"

  description             = "${local.name} PHI encryption key"
  aliases                 = [local.name]
  enable_key_rotation     = true
  deletion_window_in_days = 7

  # Default policy gives the account root full access, so IAM policies on the
  # function roles (lambda.tf) control use of the key.
  enable_default_policy = true

  key_statements = [
    {
      # Encrypted log groups. Scoped to this account's log groups.
      sid       = "CloudWatchLogs"
      actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
      resources = ["*"]
      principals = [{
        type        = "Service"
        identifiers = ["logs.${var.region}.amazonaws.com"]
      }]
      condition = [{
        test     = "ArnLike"
        variable = "kms:EncryptionContext:aws:logs:arn"
        values   = ["arn:${local.partition}:logs:${var.region}:${local.account_id}:log-group:*"]
      }]
    },
    {
      # S3 event notifications into the KMS-encrypted intake queue.
      # SourceAccount, not the bucket ARN: the bucket depends on this key.
      sid       = "S3EventNotifications"
      actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
      resources = ["*"]
      principals = [{
        type        = "Service"
        identifiers = ["s3.amazonaws.com"]
      }]
      condition = [{
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account_id]
      }]
    },
  ]
}
