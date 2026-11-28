variable "aws_profile" {
  description = "AWS CLI profile to deploy with. Leave null to use the default credential chain (environment variables, default profile or an IAM role)."
  type        = string
  default     = null
}

variable "region" {
  description = "AWS Region to deploy into. Must offer the Bedrock model in model_id."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short name used as the prefix for every resource name."
  type        = string
  default     = "doc-processing"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,24}$", var.project_name))
    error_message = "Use 3 to 25 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "environment" {
  description = "Environment name added to resource names, such as demo or dev."
  type        = string
  default     = "demo"
}

variable "model_id" {
  description = "Bedrock model or inference profile ID that reads the documents."
  type        = string
  default     = "us.amazon.nova-2-lite-v1:0"
}

variable "max_output_tokens" {
  description = "Most tokens the model may return for one document."
  type        = number
  default     = 2048
}

variable "review_confidence" {
  description = "Values Textract read with less confidence than this (0 to 100) are flagged for review."
  type        = number
  default     = 90

  validation {
    condition     = var.review_confidence >= 0 && var.review_confidence <= 100
    error_message = "Use a number from 0 to 100."
  }
}

variable "log_retention_days" {
  description = "How long to keep Lambda logs."
  type        = number
  default     = 14
}

variable "force_destroy_bucket" {
  description = "Allow terraform destroy to delete the bucket even when it holds documents. Keep true for a demo."
  type        = bool
  default     = true
}

variable "upload_link_expires_seconds" {
  description = "How long an upload link from the API stays valid."
  type        = number
  default     = 300
}

variable "max_concurrent_extractions" {
  description = "Most documents read by the model at the same time (2 to 1000)."
  type        = number
  default     = 5
}
