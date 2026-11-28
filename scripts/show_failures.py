"""Show what is in the two dead-letter queues, without removing anything.

Usage:
    python scripts/show_failures.py --intake-dlq URL --extracted-dlq URL [--region REGION]

The intake dead-letter queue holds uploads that could not be read: either
rejected by the extract function with a reason, or failed three times. The
extracted-data dead-letter queue holds extracted data that could not be saved.
Only reference numbers and reasons are printed, never extracted values.

The Makefile's "failures" target fills in the queue URLs from the Terraform
outputs.
"""

import argparse
import json
from urllib.parse import unquote_plus

import boto3

MAX_MESSAGES_TO_SHOW = 10


def peek_messages(sqs: object, queue_url: str) -> list[dict]:
    """Read up to ten messages and leave them in the queue.

    A visibility timeout of zero makes each message visible again straight
    away, so this only looks.

    Args:
        sqs: A boto3 SQS client.
        queue_url: The queue URL.

    Returns:
        The messages read.
    """
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=MAX_MESSAGES_TO_SHOW,
        VisibilityTimeout=0,
        WaitTimeSeconds=1,
    )
    return response.get("Messages", [])


def describe(body: dict) -> str:
    """Describe one dead-letter message in a line.

    Args:
        body: The parsed message body.

    Returns:
        The reference number and why it is there.
    """
    if "reason" in body:
        return f"{body['referenceNumber']}  rejected: {body['reason']}"
    if "Records" in body:
        key = unquote_plus(body["Records"][0]["s3"]["object"]["key"])
        return f"{key}  failed 3 times (see the extract function's logs)"
    reference = body.get("referenceNumber", "unknown document")
    return f"{reference}  could not be saved after 3 attempts"


def show_queue(sqs: object, title: str, queue_url: str) -> None:
    """Print a dead-letter queue's message count and its messages.

    Args:
        sqs: A boto3 SQS client.
        title: The heading to print.
        queue_url: The queue URL.
    """
    attributes = sqs.get_queue_attributes(
        QueueUrl=queue_url, AttributeNames=["ApproximateNumberOfMessages"]
    )["Attributes"]
    print(f"{title}: {attributes['ApproximateNumberOfMessages']} message(s)")
    for message in peek_messages(sqs, queue_url):
        print(f"  {describe(json.loads(message['Body']))}")


def main() -> None:
    """Read the arguments and show both dead-letter queues."""
    parser = argparse.ArgumentParser(description="Show the dead-letter queues")
    parser.add_argument("--intake-dlq", required=True, help="Intake dead-letter queue URL")
    parser.add_argument("--extracted-dlq", required=True, help="Extracted-data DLQ URL")
    parser.add_argument("--profile", help="AWS CLI profile")
    parser.add_argument("--region", default="us-east-1", help="AWS Region")
    arguments = parser.parse_args()

    session = boto3.Session(profile_name=arguments.profile, region_name=arguments.region)
    sqs = session.client("sqs")
    show_queue(sqs, "Uploads that could not be read", arguments.intake_dlq)
    show_queue(sqs, "Extracted data that could not be saved", arguments.extracted_dlq)


if __name__ == "__main__":
    main()
