# Clinic Document Intake with Amazon Textract and Amazon Bedrock

A serverless document intake application for a medical clinic. Patients upload an intake form or an insurance card from a public web page and receive a reference number. Amazon Textract reads the document, Amazon Bedrock maps the text to structured fields, and the result is saved to Amazon DynamoDB for clinic staff to review. Values that Textract read with low confidence are flagged for review.

The infrastructure is defined in Terraform using the [terraform-aws-modules](https://registry.terraform.io/namespaces/terraform-aws-modules) community modules.

## Overview

Clinics receive intake forms and insurance cards as paper, scans and phone photos. Front-desk staff read each one and retype the values into the practice management system, and mistakes in member IDs or dates lead to denied claims.

This application automates that step:

- **Textract reads, the model maps.** Amazon Textract is the only service that reads the document. It returns the text, form fields and checkboxes, with a confidence score for every word. Amazon Bedrock receives only Textract's text, not the image, through the Converse API and maps it to the fields for the document type, translating where needed.
- **Flags values for review.** Key values such as dates of birth and member IDs are checked against Textract. A value Textract did not read, or read below the confidence threshold, is flagged.
- **Checks flagged values with the image.** Only when fields are flagged, the model looks at the document image and reads those fields again. Fields where both readings agree are cleared. The rest stay flagged with the second reading next to them, and the record is marked `needs_review`. Most documents need one text-only model call.
- **Patients never see extracted data.** The upload page only returns a reference number. Staff review the records in DynamoDB.
- **Supports multiple document types.** Each document type is defined in one JSON file: the role the model takes, the action to perform, the fields to return, the summary columns and the fields to verify. Adding a document type requires no code changes.
- **Handles real-world documents.** Phone photos, scans, single-page PDFs and forms filled in Spanish are supported. Values are returned in English.
- **Encrypted and guarded.** Everything that holds patient data is encrypted with a customer managed KMS key, and the model call goes through Amazon Bedrock Guardrails. See [Security](#security).
- **Does not lose documents.** Documents that cannot be read are saved as `failed` records with the reason and sent to a dead-letter queue (DLQ). Temporary errors are retried automatically.

Two document types are included: a patient intake form and a health insurance card. Sample documents with fictional data are provided in `samples/`.

## Architecture

![Architecture](docs/architecture.png)

### Processing flow

1. The patient opens the upload page, served from a private S3 bucket through Amazon CloudFront.
2. The page asks for an upload link at `/api/uploads`. CloudFront forwards the request to Amazon API Gateway, and the `create-upload-url` Lambda function returns a reference number and a pre-signed S3 URL, valid for 5 minutes and for one file.
3. The page uploads the document to a private S3 bucket under `uploads/<document type>/<reference number>`.
4. Amazon S3 sends an event notification to the intake Amazon SQS queue.
5. The `extract-document` function reads the document with Amazon Textract `AnalyzeDocument` (forms).
6. The function saves Textract's full output to S3, sends Textract's text to Amazon Bedrock, and checks the answer against Textract. If fields are flagged, it sends the image to Amazon Bedrock to read those fields again. It then queues the result.
7. The `save-document` function writes the record to DynamoDB.
8. Clinic staff review the records in the DynamoDB console.

### Record status

| Status | Meaning |
|---|---|
| `extracted` | All verified fields were confirmed by Textract |
| `needs_review` | One or more fields need checking. `flaggedFields` lists them and `secondOpinion` has the image check's reading of each. |
| `failed` | The document could not be read. `reason` says why. |

### Error handling

| Case | Behavior |
|---|---|
| Unsupported file type or document type | Rejected by the API with HTTP 400 before upload |
| Document larger than the Textract limit (10 MB) | Saved as `failed` and sent to the intake DLQ |
| Document does not match the selected document type | Saved as `failed` and sent to the intake DLQ |
| Document Textract cannot read | Saved as `failed` and sent to the intake DLQ |
| Document text blocked by the guardrail (prompt attack) | Saved as `failed` and sent to the intake DLQ |
| Temporary error (throttling, timeout) | Retried up to 3 times, then sent to the intake DLQ |
| Record cannot be saved | Retried, then sent to the extracted-data DLQ |

### AWS services

| Service | Purpose |
|---|---|
| Amazon CloudFront | Serves the upload page and forwards `/api/*` to API Gateway |
| Amazon API Gateway (HTTP API) | Upload links. Throttled to 5 requests per second. |
| AWS Lambda | Three Python 3.12 functions on arm64 |
| Amazon S3 | Private buckets for the upload page and the uploaded documents. Documents expire after 30 days. |
| Amazon SQS | Intake and extracted-data queues, each with a DLQ |
| Amazon Textract | Reads text, form fields and checkboxes with confidence scores |
| Amazon Bedrock | Maps Textract's text to fields with Amazon Nova 2 Lite (configurable) |
| Amazon Bedrock Guardrails | Blocks prompt attacks in document text and masks SSN, card and bank account numbers |
| AWS KMS | Customer managed key, with rotation, for every place patient data is stored |
| Amazon DynamoDB | One record per document, with a status index and point-in-time recovery |
| Amazon CloudWatch and AWS X-Ray | Structured JSON logs and request tracing |
| AWS IAM | One least-privilege role per function |

### Project structure

```text
.
├── infra/                    Terraform, one file per AWS service
├── web/                      Upload page (static HTML)
├── src/
│   ├── create_upload_url/    Lambda: reference numbers and upload links
│   ├── extract_document/     Lambda: Textract and Bedrock extraction
│   │   ├── document_types/   One JSON definition per document type
│   │   ├── prompt_template.txt
│   │   ├── textract_reader.py
│   │   └── image_check.py
│   └── save_document/        Lambda: DynamoDB writes
├── samples/                  Sample documents and expected results
├── scripts/                  Upload, results and DLQ helpers
├── assets/                   Screenshots
├── docs/                     Architecture diagram
├── tests/                    Unit tests
└── Makefile                  Shortcut commands
```

### Terraform modules

Each AWS service has its own file in `infra/`. `main.tf` holds the shared values.

| File | Module or resource | Role |
|---|---|---|
| `s3.tf` | `website_bucket` | Holds the upload page. Readable only by CloudFront. |
| `cloudfront.tf` | `website_cdn` | Serves the page and forwards `/api/*` to API Gateway |
| `apigateway.tf` | `upload_api` | Route `POST /api/uploads` |
| `lambda.tf` | `create_upload_url` | Validates the document type and file type, returns a reference number and upload link |
| `s3.tf` | `documents_bucket` | Stores uploads under `uploads/<document type>/` and Textract output under `textract/` |
| `s3.tf` | `documents_bucket_notification` | Sends new-file events to the intake queue |
| `sqs.tf` | `intake_queue` | Holds new uploads and documents that cannot be read |
| `lambda.tf` | `extract_document` | Calls Textract and Bedrock, checks flagged fields, up to 5 documents in parallel |
| `sqs.tf` | `extracted_data_queue` | Holds results and records that cannot be saved |
| `lambda.tf` | `save_document` | Writes records to DynamoDB |
| `dynamodb.tf` | `documents_table` | One record per document, keyed by reference number, with the `status-submittedAt` index |
| `kms.tf` | `kms` | Customer managed key for the documents bucket, queues, table, logs and Lambda settings |
| `bedrock.tf` | `aws_bedrock_guardrail` | Guardrail and its published version, used by `extract_document` |

All resource names start with `doc-processing-demo-`.

## Prerequisites

- An AWS account with permission to create the resources above. A sandbox account is recommended. Do not use the root user.
- AWS CLI v2 ([install guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html))
- Terraform 1.9 or later ([install guide](https://developer.hashicorp.com/terraform/install))
- Python 3.12 or later

On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install).

Verify the tools:

```bash
aws --version
terraform -version
python3 --version
```

Install the package used by the helper scripts:

```bash
python3 -m pip install boto3
```

Amazon Bedrock and Amazon Textract require no setup. Amazon Nova models are available to all accounts by default.

## Configure AWS credentials

Replace `<profile-name>` with the AWS CLI profile to deploy with.

```bash
aws configure --profile <profile-name>
aws sts get-caller-identity --profile <profile-name>
export AWS_PROFILE=<profile-name>
export AWS_REGION=us-east-1
```

## Deployment

Clone the repository:

```bash
git clone https://github.com/<github-username>/bedrock-document-processing.git
cd bedrock-document-processing
```

### Deploy with Terraform

All Terraform files are in `infra/`.

```bash
cd infra
terraform init
terraform fmt
terraform validate
terraform plan -out=tfplan
terraform apply tfplan
terraform output
```

The profile can also be set once in `infra/terraform.tfvars` (see [Configuration](#configuration)).

| Output | Description |
|---|---|
| `website_url` | Public upload page |
| `upload_api_url` | Endpoint that returns upload links |
| `documents_bucket` | S3 bucket for uploaded documents |
| `documents_table` | DynamoDB table with one record per document |
| `intake_dlq_url` | DLQ for documents that cannot be read |
| `extracted_data_dlq_url` | DLQ for records that cannot be saved |

CloudFront takes a few minutes to finish deploying after `terraform apply`. Until then the page may return an error.

### Deploy with make (optional)

The `Makefile` wraps the same commands. Run it from the project root and pass the profile with `AWS_PROFILE`:

```bash
make init
make deploy AWS_PROFILE=<profile-name>
```

| Command | Action |
|---|---|
| `make init` | `terraform init` |
| `make validate` | `terraform fmt` and `terraform validate` |
| `make plan` | `terraform plan` |
| `make deploy` | `terraform apply` (prompts for `yes`) |
| `make upload` | Requests an upload link and uploads a sample |
| `make upload-all` | Uploads every sample, including the rejected ones |
| `make results` | Prints the saved records |
| `make failures` | Prints the contents of both DLQs |
| `make logs` | Follows the `extract-document` logs |
| `make test` | Runs the unit tests |
| `make lint` | Runs ruff and `terraform fmt -check` |
| `make destroy` | `terraform destroy` (prompts for `yes`) |

`make help` prints this list.

## Usage

Supported file types: JPEG, PNG and single-page PDF, up to 10 MB.

### Upload from the browser

1. Open the upload page (from `infra/`):

   ```bash
   terraform output -raw website_url
   ```

   ![Upload page](assets/upload-page.png)

2. Select the document type.
3. Select a file from the matching folder in `samples/`.
4. Choose **Upload**.

The page shows the reference number, such as `PI-7K3F9QXM`. Extracted data is not shown to the patient.

### Upload with curl

**1. Set the API endpoint:**

```bash
API_URL=$(terraform -chdir=infra output -raw upload_api_url)
```

**2. Request an upload link:**

```bash
curl -X POST "$API_URL" \
  -H "Content-Type: application/json" \
  -d '{"fileName": "card_01_front_and_back.png", "documentType": "health_insurance_card"}'
```

Example response:

```json
{
  "referenceNumber": "IC-2B4D6F8H",
  "documentType": "health_insurance_card",
  "uploadUrl": "https://doc-processing-demo-documents-...s3.amazonaws.com/uploads/health_insurance_card/IC-2B4D6F8H.png?X-Amz-Algorithm=...&X-Amz-Signature=...",
  "contentType": "image/png",
  "expiresInSeconds": 300,
  "maxBytes": 10485760
}
```

**3. Copy the `uploadUrl` value** (without the double quotes) into a variable. The single quotes are required because the URL contains `&` characters.

```bash
UPLOAD_URL='paste-the-upload-url-here'
```

**4. Upload the file:**

```bash
curl -X PUT \
  -H "Content-Type: image/png" \
  --upload-file samples/health_insurance_card/card_01_front_and_back.png \
  "$UPLOAD_URL"
```

An empty response means the upload succeeded. The `Content-Type` header must match `contentType` from step 2.

`make upload` runs steps 1 to 4 in one command:

```bash
make upload DOCUMENT_TYPE=health_insurance_card SAMPLE=samples/health_insurance_card/card_01_front_and_back.png
```

Valid values for `documentType` are the file names in `src/extract_document/document_types/` without `.json`.

### Review the records

**DynamoDB console:** open **DynamoDB > Explore items** and select the table ending in `-documents`.

Records hold only what clinic staff use: reference number, document type, status, submitted time, the summary columns for the document type, flagged fields with their second readings, and the full extracted `fields`. Technical details (S3 key, model, token counts, Textract output location) are in the `extract-document` CloudWatch logs, searchable by reference number. Textract's output for a document is at `textract/<document type>/<reference number>.json` in the documents bucket.

To list only the documents that need review, choose **Query**, select the `status-submittedAt` index and enter `needs_review` as the status.

**Command line:**

```bash
python3 scripts/show_results.py --table $(terraform -chdir=infra output -raw documents_table)
```

The expected values for each sample are in `samples/expected/<document type>/`.

**Other places to look:**

| Location | Content |
|---|---|
| S3, bucket ending in `-documents-...` | Uploaded documents under `uploads/` and Textract output under `textract/` |
| CloudWatch > X-Ray traces > Trace map | The path of each request through the services |
| CloudWatch > Log groups | Logs for each function. Document contents are never logged. |

### Test the error handling

Upload every sample with `make upload-all`, or upload the files in `samples/rejected/` as a patient intake form. Then inspect the DLQs:

```bash
python3 scripts/show_failures.py \
  --intake-dlq $(terraform -chdir=infra output -raw intake_dlq_url) \
  --extracted-dlq $(terraform -chdir=infra output -raw extracted_data_dlq_url)
```

| Sample | Expected result |
|---|---|
| `patient_intake_form/intake_01_complete.jpeg` | Saved |
| `patient_intake_form/intake_02_self_pay_spanish.png` | Saved with empty insurance fields, reason for visit in English |
| `patient_intake_form/intake_03_photo.jpeg` | Saved from a tilted phone photo. Handwritten dates may be flagged. |
| `patient_intake_form/intake_04_scan.pdf` | Saved from a PDF scan |
| `patient_intake_form/intake_05_ssn.jpeg` | `needs_review`: the SSN written in the member ID field is masked, and the member ID is flagged so staff ask for the real one |
| `health_insurance_card/card_01_front_and_back.png` | Saved with front and back details |
| `health_insurance_card/card_02_front_photo.jpeg` | Saved from a phone photo of the front. Contact fields are empty. |
| `rejected/receipt.jpeg` | Saved as `failed`: not the expected document |
| `rejected/intake_prompt_attack.jpeg` | Saved as `failed`: blocked by the guardrail. The reason for visit tells the model to ignore its instructions. |
| `rejected/intake_form.webp` | Rejected by the API with HTTP 400 |

In the console, open **SQS**, select the queue ending in `-intake-dlq` and choose **Send and receive messages > Poll for messages**.

## Configuration

All variables have defaults. To override them:

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars
```

Edit `infra/terraform.tfvars`, then run `terraform plan -out=tfplan` and `terraform apply tfplan` from `infra/`.

## Adding a document type

Each document type is a JSON file in `src/extract_document/document_types/`. The file name, without `.json`, is the document type ID used by the API.

| Key | Description |
|---|---|
| `name` | Display name on the upload page |
| `referencePrefix` | Start of the reference number, such as `PI` |
| `description` | What the document is. Used in the prompt and the rejection reason. |
| `role` | Who the model acts as. Sent as the system prompt. |
| `action` | What the model does with the document |
| `rules` | Extra instructions for this document type (optional) |
| `summaryFields` | Values copied to their own DynamoDB attributes. Attribute name to field path. |
| `verifyFields` | Field paths checked against Textract and flagged when not confirmed |
| `fields` | The JSON object to fill in. Use `""` for a value, `[""]` for a list and nested objects for groups. |

Example `src/extract_document/document_types/referral_letter.json`:

```json
{
  "name": "Referral letter",
  "referencePrefix": "RL",
  "description": "a referral letter from a physician to a specialist",
  "role": "You are a referral coordinator at a specialist clinic. You enter incoming referrals into the scheduling system.",
  "action": "Read the referral letter and copy the patient, referring provider and referral details into the JSON object below.",
  "rules": ["Write dates as MM/DD/YYYY."],
  "summaryFields": {
    "patientName": "patient.fullName",
    "referringProvider": "referral.referringProvider"
  },
  "verifyFields": ["patient.dateOfBirth", "referral.referringProviderNpi"],
  "fields": {
    "patient": { "fullName": "", "dateOfBirth": "", "phone": "" },
    "referral": { "referringProvider": "", "referringProviderNpi": "", "reason": "", "urgency": "" }
  }
}
```

The instructions shared by every document type are in `src/extract_document/prompt_template.txt`.

Deploy the change from `infra/`:

```bash
terraform plan -out=tfplan
terraform apply tfplan
```

The new document type appears in the API and on the upload page.

## Security

| Control | Where | What it does |
|---|---|---|
| Customer managed KMS key | `kms.tf` | Encrypts the documents bucket (with S3 Bucket Keys), both queues and DLQs, the DynamoDB table, Lambda log groups and Lambda environment variables. Key rotation is on. |
| Least-privilege IAM | `lambda.tf` | One role per function. Each role can only use the key, buckets, queues and table it needs. |
| Bedrock Guardrails: prompt attacks | `bedrock.tf` | The text read from the document is sent as guard content, so the guardrail checks it for instructions aimed at the model. A blocked document is saved as `failed`. |
| Bedrock Guardrails: PII masking | `bedrock.tf` | Social Security, card and bank account numbers are masked on the way in and out, on both model calls. SSNs are matched by a regex for anything shaped like `123-45-6789`, valid or not, and shown as `{SSN}`. The built-in SSN detector is not used, because it skips invalid numbers and stacks duplicate tags when it overlaps the regex. The forms don't ask for them, so they never reach the model or the table. A masked value is always flagged for review. |
| Private storage, TLS only | `s3.tf` | Both buckets block public access and deny non-HTTPS requests. The upload page bucket is readable only by CloudFront. |
| Short-lived upload links | `src/create_upload_url/` | One file, 5 minutes, fixed content type, `uploads/` only. |
| Security headers | `cloudfront.tf` | HSTS, X-Frame-Options, X-Content-Type-Options and Referrer-Policy on the upload page. |
| No patient data in logs | `src/` | Logs hold document IDs, status, token counts and field names only. |

The upload page bucket uses S3 managed keys. It only holds the public page, never patient data.

### Raw documents

The uploaded document (`uploads/`) and Textract's full output (`textract/`) are the most sensitive data in the system. They are kept unmasked as the record of exactly what was on the page. Masking Textract's output alone would not remove anything, since the original image holds the same values.

They are protected instead of masked:

- Encrypted with the customer managed KMS key in a private, HTTPS-only bucket.
- Only `extract_document` can read `uploads/` and write `textract/`.
- Deleted after 30 days by the bucket lifecycle rule.
- Staff work from the DynamoDB records, where the guardrail has already masked Social Security, card and bank account numbers.

## Production considerations

- **Human review.** Flagged records still need a person. A production setup replaces console access with a review application, for example with Amazon Cognito sign-in, that shows the document next to the fields and records who approved each correction.
- **Access to raw documents.** Reviewers get access to records only. The document image is shown through the review application, not through direct S3 access.
- **Retention.** Raw documents and Textract output can be deleted shortly after a record is approved, while the record is kept. Set the lifecycle rule to match clinic policy.
- **Sensitive data monitoring.** Amazon Macie can scan the documents bucket and alert on sensitive data where it is not expected.
- **Public upload page.** Add AWS WAF rate limiting and a CAPTCHA in front of CloudFront.
- **Textract features.** This demo uses the forms feature. Turn on tables for documents with tables and signatures to detect signed lines. Each feature is billed per page.
- **Multi-page documents.** `AnalyzeDocument` reads single pages. Multi-page PDFs need the asynchronous `StartDocumentAnalysis` API.
- **Managed alternative.** Amazon Bedrock Data Automation classifies documents and extracts fields from a blueprint with confidence scores, with less custom code. This project shows the same steps built from individual services.

## Healthcare data

For production use with protected health information (PHI):

- Sign a Business Associate Addendum (BAA) with AWS. Every service used here is HIPAA eligible.
- Apply an AWS Organizations AI services opt-out policy. Amazon Textract may otherwise use document content to improve the service. Amazon Bedrock does not use prompts or responses to train models.
- Turn on AWS CloudTrail data events for the documents bucket and table.
- Set retention and access rules for raw documents (see [Production considerations](#production-considerations)).

## Clean up

```bash
cd infra
terraform plan -destroy
terraform destroy
cd ..
```

Or from the project root: `make destroy`.

`terraform plan -destroy` lists what will be deleted. `terraform destroy` prompts for `yes` and removes every resource, including uploaded documents. The KMS key is scheduled for deletion and removed after 7 days, the AWS minimum.
