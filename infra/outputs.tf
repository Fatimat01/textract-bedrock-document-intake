output "website_url" {
  description = "The public upload page."
  value       = "${local.website_url}/"
}

output "upload_api_url" {
  description = "POST a file name and document type here to get an upload link."
  value       = "${local.website_url}/api/uploads"
}

output "documents_bucket" {
  description = "Bucket that holds the uploaded documents, under uploads/."
  value       = module.documents_bucket.s3_bucket_id
}

output "documents_table" {
  description = "DynamoDB table that holds one record per document."
  value       = module.documents_table.dynamodb_table_id
}

output "intake_queue_url" {
  description = "Uploads waiting to be read."
  value       = module.intake_queue.queue_url
}

output "intake_dlq_url" {
  description = "Uploads that could not be read: rejected documents and repeated failures."
  value       = module.intake_queue.dead_letter_queue_url
}

output "extracted_data_queue_url" {
  description = "Extracted data waiting to be saved."
  value       = module.extracted_data_queue.queue_url
}

output "extracted_data_dlq_url" {
  description = "Extracted data that could not be saved after three attempts."
  value       = module.extracted_data_queue.dead_letter_queue_url
}

output "extract_function_name" {
  description = "Function that reads documents with Textract and Bedrock."
  value       = module.extract_document.lambda_function_name
}

output "save_function_name" {
  description = "Function that saves extracted data to DynamoDB."
  value       = module.save_document.lambda_function_name
}
