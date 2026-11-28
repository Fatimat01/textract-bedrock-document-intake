# Bedrock Guardrail on the extraction call.
#   - Prompt attack filter on the document text (input only). Text on an
#     uploaded form is untrusted, e.g. "ignore previous instructions".
#   - SSN, card and bank account numbers masked on input and output.
#     None of the forms ask for them, so they never reach the model or DynamoDB.
#   - Regex backstop for anything shaped like an SSN (123-45-6789). The built-in
#     detector skips numbers that aren't valid SSNs (e.g. 9xx area), but patients
#     still write them. Pattern match is predictable.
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
      for_each = ["US_SOCIAL_SECURITY_NUMBER", "CREDIT_DEBIT_CARD_NUMBER", "US_BANK_ACCOUNT_NUMBER"]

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
