"""Unit tests for the save_document function. No AWS calls are made."""

import json
from types import ModuleType

BASE = {
    "referenceNumber": "PI-7K3F9QXM",
    "documentType": "patient_intake_form",
    "submittedAt": "2026-11-27T15:00:00.000Z",
}

MESSAGE = BASE | {
    "status": "needs_review",
    "flaggedFields": ["patient.dateOfBirth"],
    "secondOpinion": {"patient.dateOfBirth": "07/19/1986"},
    "summary": {"patientLastName": "Raman", "memberId": "LSH448120937"},
    "extracted": {
        "patient": {"firstName": "Priya", "lastName": "Raman"},
        "visit": {"allergies": ["Penicillin"]},
    },
}

FAILED = BASE | {"status": "failed", "reason": "Not a patient intake form."}


class FakeTable:
    """Records the items put into it, and can fail on request."""

    def __init__(self, fail: bool = False) -> None:
        """Start empty.

        Args:
            fail: True to raise on every put_item call.
        """
        self.items: list[dict] = []
        self.fail = fail

    def put_item(self, Item: dict) -> dict:  # noqa: N803 (boto3 names)
        """Record the item, or raise if set to fail."""
        if self.fail:
            raise RuntimeError("DynamoDB unavailable")
        self.items.append(Item)
        return {}


def sqs_event(*bodies: str) -> dict:
    """Build an SQS event with one record per body.

    Args:
        *bodies: The message bodies.

    Returns:
        The event.
    """
    records = [
        {"messageId": f"message-{number}", "body": body}
        for number, body in enumerate(bodies, start=1)
    ]
    return {"Records": records}


def test_a_message_is_saved_with_its_fields_and_status(save_module: ModuleType):
    table = FakeTable()
    save_module.table = table

    result = save_module.handler(sqs_event(json.dumps(MESSAGE)), None)

    assert result == {"batchItemFailures": []}
    item = table.items[0]
    assert item["referenceNumber"] == "PI-7K3F9QXM"
    assert item["status"] == "needs_review"
    assert item["flaggedFields"] == ["patient.dateOfBirth"]
    assert item["secondOpinion"] == {"patient.dateOfBirth": "07/19/1986"}
    assert item["submittedAt"] == "2026-11-27T15:00:00.000Z"
    assert item["fields"] == MESSAGE["extracted"]


def test_summary_fields_become_their_own_attributes(save_module: ModuleType):
    table = FakeTable()
    save_module.table = table

    save_module.handler(sqs_event(json.dumps(MESSAGE)), None)

    assert table.items[0]["patientLastName"] == "Raman"
    assert table.items[0]["memberId"] == "LSH448120937"


def test_a_summary_field_cannot_replace_a_record_attribute(save_module: ModuleType):
    table = FakeTable()
    save_module.table = table
    message = MESSAGE | {"summary": {"status": "approved"}}

    save_module.handler(sqs_event(json.dumps(message)), None)

    assert table.items[0]["status"] == "needs_review"


def test_a_failed_document_is_saved_with_its_reason(save_module: ModuleType):
    table = FakeTable()
    save_module.table = table

    result = save_module.handler(sqs_event(json.dumps(FAILED)), None)

    assert result == {"batchItemFailures": []}
    item = table.items[0]
    assert item["status"] == "failed"
    assert item["reason"] == "Not a patient intake form."
    assert "fields" not in item


def test_only_the_failed_message_is_reported(save_module: ModuleType):
    save_module.table = FakeTable()

    result = save_module.handler(sqs_event(json.dumps(MESSAGE), "not json"), None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "message-2"}]}


def test_a_database_error_reports_the_message_for_retry(save_module: ModuleType):
    save_module.table = FakeTable(fail=True)

    result = save_module.handler(sqs_event(json.dumps(MESSAGE)), None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "message-1"}]}


def test_the_item_holds_only_staff_fields(save_module: ModuleType):
    table = FakeTable()
    save_module.table = table

    save_module.handler(sqs_event(json.dumps(MESSAGE)), None)

    assert sorted(table.items[0]) == sorted(
        [
            "referenceNumber",
            "documentType",
            "status",
            "submittedAt",
            "flaggedFields",
            "secondOpinion",
            "patientLastName",
            "memberId",
            "fields",
        ]
    )
