# Shared data sources and locals.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  name       = "${var.project_name}-${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  # Inference profiles (us.*) route to the base model across Regions.
  # IAM needs both ARNs.
  foundation_model_id = replace(var.model_id, "/^(us|eu|apac|jp|global|us-gov)\\./", "")
  bedrock_resources = [
    "arn:${local.partition}:bedrock:*::foundation-model/${local.foundation_model_id}",
    "arn:${local.partition}:bedrock:${var.region}:${local.account_id}:inference-profile/${var.model_id}",
  ]

  upload_prefix   = "uploads/"
  textract_prefix = "textract/"

  # Returned by Bedrock when the guardrail blocks a request (bedrock.tf).
  guardrail_blocked_message = "BLOCKED_BY_GUARDRAIL"

  # Document types come from src/extract_document/document_types/*.json.
  # New file + apply = new type in the API and the page.
  document_types_dir = "${path.module}/../src/extract_document/document_types"
  document_types = {
    for file in fileset(local.document_types_dir, "*.json") :
    trimsuffix(file, ".json") => jsondecode(file("${local.document_types_dir}/${file}"))
  }
  reference_prefixes = { for id, type in local.document_types : id => type.referencePrefix }

  website_dir = "${path.module}/../web"
  website_url = "https://${module.website_cdn.cloudfront_distribution_domain_name}"

  # Queue visibility timeout = 6x function timeout (AWS guidance for SQS triggers).
  extract_timeout_seconds = 60
  save_timeout_seconds    = 30

  dlq_retention_seconds = 1209600 # 14 days (SQS max)
}
