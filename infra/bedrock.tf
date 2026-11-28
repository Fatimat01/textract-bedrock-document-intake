# Bedrock Guardrail on the extraction call.
#   - Prompt attack filter on the document text (input only). Text on an
#     uploaded form is untrusted, e.g. "ignore previous instructions".
#   - Card and bank account numbers masked on input and output (built-in detectors).
#   - SSNs masked by a regex only: anything shaped like 123-45-6789, valid or not.
#     The built-in SSN detector skips invalid numbers (e.g. 9xx area), and when it
#     does match it overlaps the regex and stacks tags ({US_SOCIAL_SECURITY_NUMBER}
#     twice plus {SSN}). One rule per pattern = one tag.
#   None of the forms ask for these, so they never reach the model or DynamoDB.
# Blocked messages are a fixed marker; extract_document treats it as a failed doc.

resource "aws_bedrock_guardrail" "extraction" {
  name                      = "${local.name}-extraction"
  description               = "Prompt attack filter and PII masking for document extraction."
  blocked_input_messaging   = local.guardrail_blocked_message
  blocked_outputs_messaging = local.guardrail_blocked_message

  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE" # PROMPT_ATTACK only applies to input
    }
  }

  sensitive_information_policy_config {
    dynamic "pii_entities_config" {
      for_each = ["CREDIT_DEBIT_CARD_NUMBER", "US_BANK_ACCOUNT_NUMBER"]

      content {
        type           = pii_entities_config.value
        action         = "ANONYMIZE"
        input_action   = "ANONYMIZE"
        input_enabled  = true
        output_action  = "ANONYMIZE"
        output_enabled = true
      }
    }

    regexes_config {
      name           = "SSN"
      description    = "Anything shaped like an SSN, valid or not."
      pattern        = "\\b\\d{3}-\\d{2}-\\d{4}\\b"
      action         = "ANONYMIZE"
      input_action   = "ANONYMIZE"
      input_enabled  = true
      output_action  = "ANONYMIZE"
      output_enabled = true
    }
  }
}

# Pinned version. Re-applying after a guardrail change publishes a new one.
resource "aws_bedrock_guardrail_version" "extraction" {
  guardrail_arn = aws_bedrock_guardrail.extraction.guardrail_arn
  description   = "Managed by Terraform"

  lifecycle {
    replace_triggered_by = [aws_bedrock_guardrail.extraction]
  }
}
