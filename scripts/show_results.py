"""Print the documents saved in the DynamoDB table, one block per document.

Usage:
    python scripts/show_results.py --table TABLE_NAME [--profile PROFILE] [--region REGION]

The Makefile's "results" target fills in the table name from the Terraform
outputs.
"""

import argparse

import boto3


def read_documents(table_name: str, session: boto3.session.Session) -> list[dict]:
    """Read every item in the table.

    Args:
        table_name: The DynamoDB table name.
        session: The boto3 session to use.

    Returns:
        The items, newest first.
    """
    table = session.resource("dynamodb").Table(table_name)
    response = table.scan()
    items = response["Items"]
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response["Items"])
    return sorted(items, key=lambda item: item.get("processedAt", ""), reverse=True)


def print_fields(fields: dict, indent: int = 2) -> None:
    """Print extracted fields, with each group of fields indented under its name.

    Args:
        fields: The field names and values.
        indent: How many spaces to indent this level.
    """
    pad = " " * indent
    for name, value in fields.items():
        if isinstance(value, dict):
            print(f"{pad}{name}")
            print_fields(value, indent + 2)
        elif isinstance(value, list):
            print(f"{pad}{name:<34} {', '.join(str(item) for item in value)}")
        else:
            print(f"{pad}{name:<34} {value}")


def print_document(item: dict) -> None:
    """Print one processed document.

    Args:
        item: The DynamoDB item.
    """
    print("=" * 72)
    print(f"Reference: {item.get('referenceNumber', '')}   Type: {item.get('documentType', '')}")
    print(f"Status:    {item.get('status', '')}   Submitted: {item.get('submittedAt', '')}")
    if item.get("status") == "failed":
        print(f"Reason:    {item.get('reason', '')}")
        return
    if item.get("flaggedFields"):
        print(f"Check:     {', '.join(item['flaggedFields'])}")
    for path, value in item.get("secondOpinion", {}).items():
        print(f"           {path}: second reading {value!r}")
    print_fields(item.get("fields", {}))


def main() -> None:
    """Read the arguments and print every document."""
    parser = argparse.ArgumentParser(description="Show processed documents")
    parser.add_argument("--table", required=True, help="DynamoDB table name")
    parser.add_argument("--profile", help="AWS CLI profile")
    parser.add_argument("--region", default="us-east-1", help="AWS Region")
    arguments = parser.parse_args()

    session = boto3.Session(profile_name=arguments.profile, region_name=arguments.region)
    documents = read_documents(arguments.table, session)
    if not documents:
        print("No documents yet. Upload one with: make upload")
        return
    for item in documents:
        print_document(item)
    print("=" * 72)
    print(f"{len(documents)} document(s)")


if __name__ == "__main__":
    main()
