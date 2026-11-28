# SQS queues, each with a DLQ.

# New uploads -> extract_document.
module "intake_queue" {
  source  = "terraform-aws-modules/sqs/aws"
  version = "~> 5.2"

  name                       = "${local.name}-intake"
  sqs_managed_sse_enabled    = false
  kms_master_key_id          = module.kms.key_arn
  visibility_timeout_seconds = local.extract_timeout_seconds * 6
  message_retention_seconds  = 345600 # 4 days

  # 3 receives, then DLQ. extract_document also sends unreadable docs here directly.
  create_dlq                    = true
  dlq_sqs_managed_sse_enabled   = false
  dlq_kms_master_key_id         = module.kms.key_arn
  dlq_message_retention_seconds = local.dlq_retention_seconds
  redrive_policy = {
    maxReceiveCount = 3
  }
}

# Extraction results -> save_document.
module "extracted_data_queue" {
  source  = "terraform-aws-modules/sqs/aws"
  version = "~> 5.2"

  name                       = "${local.name}-extracted-data"
  sqs_managed_sse_enabled    = false
  kms_master_key_id          = module.kms.key_arn
  visibility_timeout_seconds = local.save_timeout_seconds * 6
  message_retention_seconds  = 345600 # 4 days

  create_dlq                    = true
  dlq_sqs_managed_sse_enabled   = false
  dlq_kms_master_key_id         = module.kms.key_arn
  dlq_message_retention_seconds = local.dlq_retention_seconds
  redrive_policy = {
    maxReceiveCount = 3
  }
}
