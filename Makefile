# Common commands. Pick the AWS CLI profile with AWS_PROFILE, for example:
#   make deploy AWS_PROFILE=my-sandbox

AWS_PROFILE ?= default
AWS_REGION ?= us-east-1
# Terraform, boto3 and the AWS CLI all read these from the environment.
export AWS_PROFILE AWS_REGION

TF := terraform -chdir=infra
REGION ?= $(AWS_REGION)
TF_VARS := -var="region=$(REGION)" -var="aws_profile=$(AWS_PROFILE)"
DOCUMENT_TYPE ?= patient_intake_form
SAMPLE ?= samples/patient_intake_form/intake_01_complete.jpeg
# Every document type defined in src/extract_document/document_types/.
DOCUMENT_TYPES := $(basename $(notdir $(wildcard src/extract_document/document_types/*.json)))

.PHONY: help init validate plan deploy upload upload-all results failures logs test lint destroy

help: ## Show the available commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  make %-11s %s\n", $$1, $$2}'

init: ## Download the Terraform modules and providers
	$(TF) init

validate: ## Format the Terraform files and check them for mistakes
	$(TF) fmt
	$(TF) validate

plan: ## Show what Terraform will create
	$(TF) plan $(TF_VARS)

deploy: ## Create or update everything in AWS
	$(TF) apply $(TF_VARS)

upload: ## Upload one document (DOCUMENT_TYPE=type SAMPLE=path/to/file)
	python3 scripts/upload.py --api-url $$($(TF) output -raw upload_api_url) \
		--document-type $(DOCUMENT_TYPE) --file $(SAMPLE)

upload-all: ## Upload every sample, including the ones that should be rejected
	-@for type in $(DOCUMENT_TYPES); do \
		for file in samples/$$type/*; do \
			python3 scripts/upload.py --api-url $$($(TF) output -raw upload_api_url) \
				--document-type $$type --file $$file; \
		done; \
	done
	-@for file in samples/rejected/*; do \
		python3 scripts/upload.py --api-url $$($(TF) output -raw upload_api_url) \
			--document-type patient_intake_form --file $$file; \
	done

results: ## Print the records saved in DynamoDB
	python3 scripts/show_results.py --table $$($(TF) output -raw documents_table) --region $(REGION)

failures: ## Show what is in the dead-letter queues
	python3 scripts/show_failures.py --region $(REGION) \
		--intake-dlq $$($(TF) output -raw intake_dlq_url) \
		--extracted-dlq $$($(TF) output -raw extracted_data_dlq_url)

logs: ## Follow the extract function's logs
	aws logs tail /aws/lambda/$$($(TF) output -raw extract_function_name) --follow --region $(REGION)

test: ## Run the unit tests (no AWS calls)
	python3 -m pytest

lint: ## Check code style and Terraform formatting
	ruff check . && ruff format --check . && $(TF) fmt -check

destroy: ## Delete everything this project created
	$(TF) destroy $(TF_VARS)
