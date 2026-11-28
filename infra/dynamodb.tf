# Documents table. PK = the patient's reference number. Staff-facing fields only.

module "documents_table" {
  source  = "terraform-aws-modules/dynamodb-table/aws"
  version = "~> 5.5"

  name                               = "${local.name}-documents"
  hash_key                           = "referenceNumber"
  billing_mode                       = "PAY_PER_REQUEST"
  point_in_time_recovery_enabled     = true
  server_side_encryption_enabled     = true
  server_side_encryption_kms_key_arn = module.kms.key_arn
  deletion_protection_enabled        = false

  attributes = [
    {
      name = "referenceNumber"
      type = "S"
    },
    {
      name = "status"
      type = "S"
    },
    {
      name = "submittedAt"
      type = "S"
    },
  ]

  # Review queue: query by status, newest first. Avoids table scans.
  global_secondary_indexes = [
    {
      name            = "status-submittedAt"
      hash_key        = "status"
      range_key       = "submittedAt"
      projection_type = "ALL"
    }
  ]
}
