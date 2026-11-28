# Lambda functions (code in src/). One IAM role each, JSON logs, X-Ray on.

module "create_upload_url" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "~> 8.13"

  function_name = "${local.name}-create-upload-url"
  description   = "Returns a reference number and a pre-signed S3 upload link."
  handler       = "handler.handler"
  runtime       = "python3.12"
  architectures = ["arm64"]
  timeout       = 10
  memory_size   = 128
  source_path   = "${path.module}/../src/create_upload_url"

  environment_variables = {
    BUCKET_NAME        = module.documents_bucket.s3_bucket_id
    UPLOAD_PREFIX      = local.upload_prefix
    LINK_EXPIRES_IN    = tostring(var.upload_link_expires_seconds)
    REFERENCE_PREFIXES = jsonencode(local.reference_prefixes)
  }

  logging_log_format                = "JSON"
  cloudwatch_logs_retention_in_days = var.log_retention_days
  cloudwatch_logs_kms_key_id        = module.kms.key_arn
  kms_key_arn                       = module.kms.key_arn # env vars
  tracing_mode                      = "Active"
  attach_tracing_policy             = true

  create_current_version_allowed_triggers = false
  allowed_triggers = {
    UploadApi = {
      service    = "apigateway"
      source_arn = "${module.upload_api.api_execution_arn}/*/*"
    }
  }

  attach_policy_statements = true
  policy_statements = {
    # Signer needs this for SSE-KMS on the presigned PUT. Also env var decrypt.
    use_kms = {
      effect    = "Allow"
      actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
      resources = [module.kms.key_arn]
    }
    # Presigned URLs inherit this role, so uploads can only land under uploads/.
    put_uploads = {
      effect    = "Allow"
      actions   = ["s3:PutObject"]
      resources = ["${module.documents_bucket.s3_bucket_arn}/${local.upload_prefix}*"]
    }
  }
}

module "extract_document" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "~> 8.13"

  function_name = "${local.name}-extract-document"
  description   = "Reads an uploaded document with Amazon Textract and Amazon Bedrock and queues the result."
  handler       = "handler.handler"
  runtime       = "python3.12"
  architectures = ["arm64"]
  timeout       = local.extract_timeout_seconds
  memory_size   = 512
  source_path   = "${path.module}/../src/extract_document"

  environment_variables = {
    EXTRACTED_DATA_QUEUE_URL = module.extracted_data_queue.queue_url
    INTAKE_DLQ_URL           = module.intake_queue.dead_letter_queue_url
    MODEL_ID                 = var.model_id
    MAX_OUTPUT_TOKENS        = tostring(var.max_output_tokens)
    REVIEW_CONFIDENCE        = tostring(var.review_confidence)
    TEXTRACT_OUTPUT_PREFIX   = local.textract_prefix
    GUARDRAIL_ID             = aws_bedrock_guardrail.extraction.guardrail_id
    GUARDRAIL_VERSION        = aws_bedrock_guardrail_version.extraction.version
    GUARDRAIL_BLOCKED        = local.guardrail_blocked_message
  }

  logging_log_format                = "JSON"
  cloudwatch_logs_retention_in_days = var.log_retention_days
  cloudwatch_logs_kms_key_id        = module.kms.key_arn
  kms_key_arn                       = module.kms.key_arn # env vars
  tracing_mode                      = "Active"
  attach_tracing_policy             = true

  event_source_mapping = {
    intake = {
      event_source_arn        = module.intake_queue.queue_arn
      batch_size              = 5
      function_response_types = ["ReportBatchItemFailures"]
      # Cap concurrency to stay under Textract/Bedrock quotas.
      scaling_config = {
        maximum_concurrency = var.max_concurrent_extractions
      }
    }
  }

  attach_policy_statements = true
  policy_statements = {
    # Read uploads / intake queue, write Textract output / results queue.
    use_kms = {
      effect    = "Allow"
      actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
      resources = [module.kms.key_arn]
    }
    apply_guardrail = {
      effect    = "Allow"
      actions   = ["bedrock:ApplyGuardrail"]
      resources = [aws_bedrock_guardrail.extraction.guardrail_arn]
    }
    read_intake = {
      effect = "Allow"
      actions = [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
      ]
      resources = [module.intake_queue.queue_arn]
    }
    read_uploads = {
      effect    = "Allow"
      actions   = ["s3:GetObject"]
      resources = ["${module.documents_bucket.s3_bucket_arn}/${local.upload_prefix}*"]
    }
    save_textract_output = {
      effect    = "Allow"
      actions   = ["s3:PutObject"]
      resources = ["${module.documents_bucket.s3_bucket_arn}/${local.textract_prefix}*"]
    }
    read_document = {
      effect    = "Allow"
      actions   = ["textract:AnalyzeDocument"]
      resources = ["*"] # Textract doesn't support resource-level permissions
    }
    invoke_model = {
      effect    = "Allow"
      actions   = ["bedrock:InvokeModel"]
      resources = local.bedrock_resources
    }
    send_messages = {
      effect  = "Allow"
      actions = ["sqs:SendMessage"]
      resources = [
        module.extracted_data_queue.queue_arn,
        module.intake_queue.dead_letter_queue_arn,
      ]
    }
  }
}

module "save_document" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "~> 8.13"

  function_name = "${local.name}-save-document"
  description   = "Saves extracted document data from the queue to DynamoDB."
  handler       = "handler.handler"
  runtime       = "python3.12"
  architectures = ["arm64"]
  timeout       = local.save_timeout_seconds
  memory_size   = 256
  source_path   = "${path.module}/../src/save_document"

  environment_variables = {
    TABLE_NAME = module.documents_table.dynamodb_table_id
  }

  logging_log_format                = "JSON"
  cloudwatch_logs_retention_in_days = var.log_retention_days
  cloudwatch_logs_kms_key_id        = module.kms.key_arn
  kms_key_arn                       = module.kms.key_arn # env vars
  tracing_mode                      = "Active"
  attach_tracing_policy             = true

  event_source_mapping = {
    extracted_data = {
      event_source_arn        = module.extracted_data_queue.queue_arn
      batch_size              = 10
      function_response_types = ["ReportBatchItemFailures"]
    }
  }

  attach_policy_statements = true
  policy_statements = {
    # Read results queue, write the KMS-encrypted table.
    use_kms = {
      effect    = "Allow"
      actions   = ["kms:GenerateDataKey", "kms:Decrypt", "kms:Encrypt", "kms:DescribeKey"]
      resources = [module.kms.key_arn]
    }
    read_queue = {
      effect = "Allow"
      actions = [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
      ]
      resources = [module.extracted_data_queue.queue_arn]
    }
    write_table = {
      effect    = "Allow"
      actions   = ["dynamodb:PutItem"]
      resources = [module.documents_table.dynamodb_table_arn]
    }
  }
}
