"""Unit tests for the extract_document function. No AWS calls are made."""

import io
import json
from types import ModuleType

from botocore.exceptions import ClientError

PREFIX = "uploads/patient_intake_form/"
KEY = f"{PREFIX}PI-7K3F9QXM.jpeg"

ANSWER = {
    "patient": {"firstName": "Priya", "lastName": "Raman", "dateOfBirth": "08/19/1986"},
    "contact": {"phone": "555-0119"},
    "insurance": {"insuranceProvider": "Lone Star Health Plan", "memberId": "LSH448120937"},
    "visit": {"reasonForVisit": "Lower back pain", "allergies": ["Penicillin"]},
}

# Every word on the fake document, with Textract's confidence.
WORDS = {
    "Priya": 99.1,
    "Raman": 98.7,
    "08/19/1986": 97.5,
    "555-0119": 99.0,
    "LSH448120937": 96.2,
    "Lone": 99.5,
    "Star": 99.5,
}


class FakeS3:
    """Returns a fixed document for any key and records what is saved."""

    def __init__(self, document_bytes: bytes = b"image") -> None:
        """Store the document to return.

        Args:
            document_bytes: The bytes every get_object call returns.
        """
        self.document_bytes = document_bytes
        self.saved: dict[str, str] = {}

    def get_object(self, Bucket: str, Key: str) -> dict:  # noqa: N803 (boto3 names)
        """Return the stored document as an S3 body."""
        return {"Body": io.BytesIO(self.document_bytes)}

    def put_object(self, Bucket: str, Key: str, Body: str, ContentType: str) -> dict:  # noqa: N803
        """Record the saved object."""
        self.saved[Key] = Body
        return {}


class FakeTextract:
    """Returns one LINE and one WORD block per word, or raises an error."""

    def __init__(self, words: dict[str, float], error: Exception | None = None) -> None:
        """Store the words or the error.

        Args:
            words: Each word and its confidence.
            error: An error to raise instead of answering.
        """
        self.words = words
        self.error = error
        self.calls = 0

    def analyze_document(self, Document: dict, FeatureTypes: list) -> dict:  # noqa: N803
        """Return the words as Textract blocks."""
        self.calls += 1
        if self.error:
            raise self.error
        blocks = []
        for number, (text, confidence) in enumerate(self.words.items()):
            blocks.append({"Id": f"line-{number}", "BlockType": "LINE", "Text": text})
            blocks.append(
                {
                    "Id": f"word-{number}",
                    "BlockType": "WORD",
                    "Text": text,
                    "Confidence": confidence,
                }
            )
        return {"Blocks": blocks}


class FakeBedrock:
    """Returns answers from converse in order, or raises an error."""

    def __init__(
        self, answers: list[str], error: Exception | None = None, error_on_call: int = 1
    ) -> None:
        """Store the answers or the error.

        Args:
            answers: The texts the fake model returns, one per call. The last
                one repeats.
            error: An error to raise instead of answering.
            error_on_call: The call that raises the error, counting from 1.
                Later calls raise it too.
        """
        self.answers = answers
        self.error = error
        self.error_on_call = error_on_call
        self.stop_reason = "end_turn"
        self.requests: list[dict] = []

    def converse(self, **request: object) -> dict:
        """Record the request and return the next answer."""
        self.requests.append(request)
        if self.error and len(self.requests) >= self.error_on_call:
            raise self.error
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        return {
            "output": {"message": {"content": [{"text": answer}]}},
            "stopReason": self.stop_reason,
            "usage": {"inputTokens": 1500, "outputTokens": 300, "totalTokens": 1800},
        }


class FakeSQS:
    """Records the messages sent to each queue."""

    def __init__(self) -> None:
        """Start with no messages."""
        self.sent: list[tuple[str, dict]] = []

    def send_message(self, QueueUrl: str, MessageBody: str) -> dict:  # noqa: N803
        """Record the queue and message body."""
        self.sent.append((QueueUrl, json.loads(MessageBody)))
        return {"MessageId": "1"}

    def messages_to(self, queue_url: str) -> list[dict]:
        """Return the messages sent to one queue.

        Args:
            queue_url: The queue URL.

        Returns:
            The message bodies.
        """
        return [body for url, body in self.sent if url == queue_url]


def client_error(code: str) -> ClientError:
    """Build a botocore ClientError with an error code.

    Args:
        code: The AWS error code, such as "ThrottlingException".

    Returns:
        The error.
    """
    return ClientError({"Error": {"Code": code, "Message": code}}, "Operation")


def sqs_event(*keys: str) -> dict:
    """Build an SQS event with one S3 upload notification per key.

    Args:
        *keys: The object keys, URL-encoded as S3 sends them.

    Returns:
        The event.
    """
    records = []
    for number, key in enumerate(keys, start=1):
        s3_record = {
            "eventTime": "2026-11-27T15:00:00.000Z",
            "s3": {"bucket": {"name": "docs"}, "object": {"key": key}},
        }
        body = json.dumps({"Records": [s3_record]})
        records.append({"messageId": f"message-{number}", "body": body})
    return {"Records": records}


def use_fakes(
    module: ModuleType,
    answer: str = json.dumps(ANSWER),
    words: dict[str, float] | None = None,
    document_bytes: bytes = b"image",
    model_error: Exception | None = None,
    textract_error: Exception | None = None,
    image_check_answer: str = "{}",
) -> FakeSQS:
    """Replace the module's AWS clients with fakes.

    Args:
        module: The loaded extract_document handler.
        answer: The text the fake model returns on the first call.
        words: The words the fake Textract reads, with confidences.
        document_bytes: The bytes the fake S3 returns.
        model_error: An error for the fake model to raise.
        textract_error: An error for the fake Textract to raise.
        image_check_answer: The text the fake model returns on the image check.

    Returns:
        The fake SQS client, to check what was sent.
    """
    queue = FakeSQS()
    module.s3 = FakeS3(document_bytes)
    module.textract = FakeTextract(WORDS if words is None else words, textract_error)
    module.bedrock = FakeBedrock([answer, image_check_answer], model_error)
    module.sqs = queue
    return queue


def saved(module: ModuleType, queue: FakeSQS) -> dict:
    """Return the one message sent to the extracted-data queue.

    Args:
        module: The loaded extract_document handler.
        queue: The fake SQS client.

    Returns:
        The message body.
    """
    messages = queue.messages_to(module.EXTRACTED_DATA_QUEUE_URL)
    assert len(messages) == 1
    return messages[0]


def test_a_document_is_read_and_queued(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": []}
    message = saved(extract_module, queue)
    assert message["referenceNumber"] == "PI-7K3F9QXM"
    assert message["documentType"] == "patient_intake_form"
    assert message["submittedAt"] == "2026-11-27T15:00:00.000Z"
    assert message["status"] == "extracted"
    assert message["flaggedFields"] == []
    assert message["extracted"]["patient"]["lastName"] == "Raman"


def test_the_record_holds_no_technical_details(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    for name in ["documentId", "modelId", "inputTokens", "outputTokens", "textractOutputKey"]:
        assert name not in message


def test_summary_fields_are_picked_from_the_extracted_data(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    summary = saved(extract_module, queue)["summary"]
    assert summary["patientLastName"] == "Raman"
    assert summary["memberId"] == "LSH448120937"
    assert summary["reasonForVisit"] == "Lower back pain"


def test_a_value_read_with_low_confidence_is_flagged(extract_module: ModuleType):
    queue = use_fakes(extract_module, words=WORDS | {"08/19/1986": 62.0})

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    assert message["status"] == "needs_review"
    assert message["flaggedFields"] == ["patient.dateOfBirth"]
    assert message["secondOpinion"] == {"patient.dateOfBirth": ""}


def test_documents_without_flags_get_one_text_only_model_call(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    assert len(extract_module.bedrock.requests) == 1
    assert saved(extract_module, queue)["secondOpinion"] == {}


def test_a_flagged_field_the_image_confirms_is_cleared(extract_module: ModuleType):
    check = json.dumps({"patient.dateOfBirth": "08/19/1986"})
    words = WORDS | {"08/19/1986": 62.0}
    queue = use_fakes(extract_module, words=words, image_check_answer=check)

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    assert message["status"] == "extracted"
    assert message["flaggedFields"] == []
    assert len(extract_module.bedrock.requests) == 2


def test_a_flagged_field_the_image_reads_differently_stays_flagged(extract_module: ModuleType):
    check = json.dumps({"patient.dateOfBirth": "07/19/1986"})
    words = WORDS | {"08/19/1986": 62.0}
    queue = use_fakes(extract_module, words=words, image_check_answer=check)

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    assert message["status"] == "needs_review"
    assert message["flaggedFields"] == ["patient.dateOfBirth"]
    assert message["secondOpinion"] == {"patient.dateOfBirth": "07/19/1986"}


def test_the_image_check_sends_the_image_and_only_the_flagged_fields(extract_module: ModuleType):
    use_fakes(extract_module, words=WORDS | {"08/19/1986": 62.0})

    extract_module.handler(sqs_event(KEY), None)

    image_block, text_block = extract_module.bedrock.requests[1]["messages"][0]["content"]
    assert image_block["image"]["format"] == "jpeg"
    assert "patient.dateOfBirth" in text_block["text"]
    assert "insurance.memberId" not in text_block["text"]


def test_a_flagged_pdf_is_checked_as_a_document(extract_module: ModuleType):
    use_fakes(extract_module, words=WORDS | {"08/19/1986": 62.0})

    extract_module.handler(sqs_event(f"{PREFIX}PI-7K3F9QXM.pdf"), None)

    block = extract_module.bedrock.requests[1]["messages"][0]["content"][0]
    assert block["document"]["format"] == "pdf"


def test_the_image_check_is_skipped_over_the_converse_limit(extract_module: ModuleType):
    big_image = b"x" * (4 * 1024 * 1024)
    words = WORDS | {"08/19/1986": 62.0}
    queue = use_fakes(extract_module, words=words, document_bytes=big_image)

    extract_module.handler(sqs_event(KEY), None)

    assert len(extract_module.bedrock.requests) == 1
    assert saved(extract_module, queue)["flaggedFields"] == ["patient.dateOfBirth"]


def test_a_failed_image_check_leaves_the_fields_flagged(extract_module: ModuleType):
    queue = use_fakes(extract_module, words=WORDS | {"08/19/1986": 62.0})
    error = client_error("ThrottlingException")
    extract_module.bedrock = FakeBedrock([json.dumps(ANSWER)], error, error_on_call=2)

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": []}
    message = saved(extract_module, queue)
    assert message["flaggedFields"] == ["patient.dateOfBirth"]
    assert message["secondOpinion"] == {}


def test_textract_output_is_saved_for_review(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    saved(extract_module, queue)
    key = "textract/patient_intake_form/PI-7K3F9QXM.json"
    assert "LSH448120937" in extract_module.s3.saved[key]


def test_a_value_textract_did_not_read_is_flagged(extract_module: ModuleType):
    words = {word: confidence for word, confidence in WORDS.items() if word != "LSH448120937"}
    queue = use_fakes(extract_module, words=words)

    extract_module.handler(sqs_event(KEY), None)

    assert saved(extract_module, queue)["flaggedFields"] == ["insurance.memberId"]


def test_the_model_gets_textract_text_and_no_image(extract_module: ModuleType):
    use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    request = extract_module.bedrock.requests[0]
    assert request["modelId"] == "us.amazon.nova-2-lite-v1:0"
    content = request["messages"][0]["content"]
    assert content == [{"text": content[0]["text"]}]
    assert "LSH448120937" in content[0]["text"]
    assert "patient intake" in content[0]["text"]
    assert "front-desk coordinator" in request["system"][0]["text"]


def test_a_pdf_is_read(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(f"{PREFIX}PI-7K3F9QXM.pdf"), None)

    assert saved(extract_module, queue)["status"] == "extracted"


def test_each_document_type_gets_its_own_prompt(extract_module: ModuleType):
    use_fakes(extract_module)

    extract_module.handler(sqs_event("uploads/health_insurance_card/IC-2B4D6F8H.png"), None)

    request = extract_module.bedrock.requests[0]
    prompt = request["messages"][0]["content"][0]["text"]
    assert '"rxBin"' in prompt
    assert "intake" not in prompt
    assert "insurance verification" in request["system"][0]["text"]


def test_every_document_type_builds_a_complete_prompt(extract_module: ModuleType):
    for definition in extract_module.DOCUMENT_TYPES.values():
        prompt = extract_module.build_prompt(definition, "text")

        assert "$document_text" not in prompt
        assert "$fields" not in prompt
        assert definition["action"] in prompt


def test_every_document_type_names_real_fields(extract_module: ModuleType):
    for definition in extract_module.DOCUMENT_TYPES.values():
        paths = list(definition["summaryFields"].values()) + definition["verifyFields"]
        for path in paths:
            group, name = path.split(".")
            assert name in definition["fields"][group], path


def test_a_document_of_the_wrong_kind_is_recorded_as_failed(extract_module: ModuleType):
    queue = use_fakes(extract_module, answer="{}")

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": []}
    failed = saved(extract_module, queue)
    assert failed["status"] == "failed"
    assert failed["reason"] == (
        "Not a patient intake or registration form from a medical or dental office."
    )
    assert "extracted" not in failed
    dead_letter = queue.messages_to(extract_module.INTAKE_DLQ_URL)[0]
    assert dead_letter["referenceNumber"] == "PI-7K3F9QXM"


def test_an_unknown_document_type_is_recorded_as_failed(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event("uploads/tax_return/TX-2B4D6F8H.jpeg"), None)

    assert saved(extract_module, queue)["reason"] == "Unknown document type: tax_return"
    assert extract_module.textract.calls == 0


def test_an_unsupported_file_type_is_recorded_as_failed(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(f"{PREFIX}PI-7K3F9QXM.webp"), None)

    assert saved(extract_module, queue)["reason"].startswith("Unsupported file type .webp")
    assert extract_module.textract.calls == 0


def test_a_document_over_the_size_limit_is_recorded_as_failed(extract_module: ModuleType):
    size = extract_module.MAX_DOCUMENT_BYTES + 1
    queue = use_fakes(extract_module, document_bytes=b"x" * size)

    extract_module.handler(sqs_event(KEY), None)

    assert saved(extract_module, queue)["reason"] == "Document is larger than 10 MB."
    assert extract_module.textract.calls == 0


def test_a_document_textract_cannot_read_is_recorded_as_failed(extract_module: ModuleType):
    error = client_error("UnsupportedDocumentException")
    queue = use_fakes(extract_module, textract_error=error)

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": []}
    reason = saved(extract_module, queue)["reason"]
    assert reason == "Textract could not read the document: UnsupportedDocumentException"


def test_textract_throttling_is_retried(extract_module: ModuleType):
    queue = use_fakes(extract_module, textract_error=client_error("ThrottlingException"))

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "message-1"}]}
    assert queue.sent == []


def test_a_model_error_is_retried(extract_module: ModuleType):
    queue = use_fakes(extract_module, model_error=client_error("ThrottlingException"))

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "message-1"}]}
    assert queue.sent == []


def test_an_answer_without_json_is_recorded_as_failed(extract_module: ModuleType):
    queue = use_fakes(extract_module, answer="I can't read this image.")

    extract_module.handler(sqs_event(KEY), None)

    assert saved(extract_module, queue)["reason"] == "The model's answer had no JSON object."


def test_json_in_code_fences_is_read(extract_module: ModuleType):
    queue = use_fakes(extract_module, answer=f"```json\n{json.dumps(ANSWER)}\n```")

    extract_module.handler(sqs_event(KEY), None)

    assert saved(extract_module, queue)["status"] == "extracted"


def test_each_failed_message_is_reported(extract_module: ModuleType):
    use_fakes(extract_module, model_error=client_error("ThrottlingException"))

    result = extract_module.handler(sqs_event(KEY, KEY), None)

    assert result == {
        "batchItemFailures": [{"itemIdentifier": "message-1"}, {"itemIdentifier": "message-2"}]
    }


def test_the_key_is_url_decoded(extract_module: ModuleType):
    queue = use_fakes(extract_module)

    extract_module.handler(sqs_event(f"{PREFIX}PI-7K3F9QXM%28copy%29.jpeg"), None)

    assert saved(extract_module, queue)["referenceNumber"] == "PI-7K3F9QXM(copy)"


def test_the_s3_test_event_is_ignored(extract_module: ModuleType):
    queue = use_fakes(extract_module)
    event = {"Records": [{"messageId": "m", "body": json.dumps({"Event": "s3:TestEvent"})}]}

    result = extract_module.handler(event, None)

    assert result == {"batchItemFailures": []}
    assert queue.sent == []


def test_the_answer_is_shaped_to_the_defined_fields(extract_module: ModuleType):
    fields = {"patient": {"firstName": "", "lastName": ""}, "allergies": [""]}
    answer = {"patient": {"firstName": 7, "nickname": "P"}, "allergies": "Penicillin"}

    shaped = extract_module.conform(answer, fields)

    assert shaped == {"patient": {"firstName": "7", "lastName": ""}, "allergies": ["Penicillin"]}


def test_empty_list_items_are_dropped(extract_module: ModuleType):
    assert extract_module.conform(["", None, "Penicillin"], [""]) == ["Penicillin"]


def test_stacked_mask_tags_are_reduced_to_one(extract_module: ModuleType):
    answer = {"memberId": "SSN {US_SOCIAL_SECURITY_NUMBER}{US_SOCIAL_SECURITY_NUMBER}{SSN}"}

    shaped = extract_module.conform(answer, {"memberId": ""})

    assert shaped == {"memberId": "SSN {US_SOCIAL_SECURITY_NUMBER}"}


def use_guardrail(module: ModuleType) -> None:
    """Turn on the guardrail settings, as Terraform sets them."""
    module.GUARDRAIL_ID = "gr-123"
    module.GUARDRAIL_VERSION = "1"


def test_the_guardrail_checks_only_the_document_text(extract_module: ModuleType):
    use_fakes(extract_module)
    use_guardrail(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    request = extract_module.bedrock.requests[0]
    assert request["guardrailConfig"]["guardrailIdentifier"] == "gr-123"
    before, guarded, after = request["messages"][0]["content"]
    assert "LSH448120937" in guarded["guardContent"]["text"]["text"]
    assert "LSH448120937" not in before["text"] + after["text"]
    assert "Rules:" in after["text"]


def test_a_blocked_document_is_recorded_as_failed(extract_module: ModuleType):
    queue = use_fakes(extract_module, answer="BLOCKED_BY_GUARDRAIL")
    use_guardrail(extract_module)
    extract_module.bedrock.stop_reason = "guardrail_intervened"

    result = extract_module.handler(sqs_event(KEY), None)

    assert result == {"batchItemFailures": []}
    reason = saved(extract_module, queue)["reason"]
    assert reason == "Blocked by the Bedrock guardrail: possible prompt attack."


def test_a_masked_answer_is_still_saved(extract_module: ModuleType):
    queue = use_fakes(extract_module)
    use_guardrail(extract_module)
    extract_module.bedrock.stop_reason = "guardrail_intervened"

    extract_module.handler(sqs_event(KEY), None)

    assert saved(extract_module, queue)["status"] == "extracted"


def test_without_a_guardrail_the_prompt_is_one_text_block(extract_module: ModuleType):
    use_fakes(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    request = extract_module.bedrock.requests[0]
    assert "guardrailConfig" not in request
    assert len(request["messages"][0]["content"]) == 1


def test_the_image_check_goes_through_the_guardrail(extract_module: ModuleType):
    use_fakes(extract_module, words=WORDS | {"08/19/1986": 62.0})
    use_guardrail(extract_module)

    extract_module.handler(sqs_event(KEY), None)

    request = extract_module.bedrock.requests[1]
    assert request["guardrailConfig"]["guardrailIdentifier"] == "gr-123"
    image, intro, guarded, outro = request["messages"][0]["content"]
    assert "image" in image
    assert "08/19/1986" in guarded["guardContent"]["text"]["text"]
    assert "08/19/1986" not in intro["text"] + outro["text"]


def test_a_masked_value_stays_flagged(extract_module: ModuleType):
    masked = json.loads(json.dumps(ANSWER))
    masked["insurance"]["memberId"] = "{SSN}"
    check = json.dumps({"insurance.memberId": "{SSN}"})
    queue = use_fakes(extract_module, answer=json.dumps(masked), image_check_answer=check)

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    assert message["status"] == "needs_review"
    assert message["flaggedFields"] == ["insurance.memberId"]
    assert message["summary"]["memberId"] == "{SSN}"


def test_a_blocked_image_check_leaves_the_fields_flagged(extract_module: ModuleType):
    queue = use_fakes(
        extract_module,
        words=WORDS | {"08/19/1986": 62.0},
        image_check_answer="BLOCKED_BY_GUARDRAIL",
    )
    use_guardrail(extract_module)
    extract_module.bedrock.stop_reason = "guardrail_intervened"

    extract_module.handler(sqs_event(KEY), None)

    message = saved(extract_module, queue)
    assert message["flaggedFields"] == ["patient.dateOfBirth"]
    assert message["secondOpinion"] == {}
