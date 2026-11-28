# Diagram as code
# Writes docs/architecture.png. Needs Graphviz and the diagrams package


from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.aws.compute import Lambda
from diagrams.aws.database import Dynamodb
from diagrams.aws.devtools import XRay
from diagrams.aws.general import User, Users
from diagrams.aws.integration import SimpleQueueServiceSqs
from diagrams.aws.management import CloudwatchLogs
from diagrams.aws.ml import Bedrock, Textract
from diagrams.aws.network import APIGateway, CloudFront
from diagrams.aws.security import KeyManagementService
from diagrams.aws.storage import SimpleStorageServiceS3

OUTPUT = Path(__file__).resolve().parent / "architecture"

# Curved lines keep the step labels next to their lines.
GRAPH_STYLE = {
    "fontsize": "20",
    "pad": "0.4",
    "nodesep": "0.6",
    "ranksep": "0.9",
    "splines": "spline",
}
NODE_STYLE = {"fontsize": "13"}
MAIN_FLOW = {"color": "#1f4e79", "penwidth": "2", "fontsize": "12"}
FAILURE_FLOW = {"color": "#b3261e", "style": "dashed", "fontsize": "12"}
READ_FLOW = {"color": "#5b6875", "style": "dotted", "fontsize": "12"}


def draw() -> None:
    """Draw the diagram and save it as a PNG."""
    with Diagram(
        "Clinic Document Intake with Amazon Textract and Amazon Bedrock",
        filename=str(OUTPUT),
        show=False,
        direction="LR",
        graph_attr=GRAPH_STYLE,
        node_attr=NODE_STYLE,
    ):
        patients = Users("Patients")
        staff = User("Clinic staff")

        with Cluster("AWS account"):
            with Cluster("Upload page"):
                cdn = CloudFront("CloudFront")
                website = SimpleStorageServiceS3("S3\nupload page")
                api = APIGateway("API Gateway\n/api/uploads")
                link = Lambda("create-upload-url")

            with Cluster("Processing"):
                bucket = SimpleStorageServiceS3("S3\nuploaded documents")
                intake = SimpleQueueServiceSqs("SQS\nintake queue")
                extract = Lambda("extract-document")
                bedrock = Bedrock("Amazon Bedrock\nConverse + Guardrail")
                textract = Textract("Amazon Textract\nAnalyzeDocument")
                extracted = SimpleQueueServiceSqs("SQS\nextracted-data queue")
                save = Lambda("save-document")
                table = Dynamodb("DynamoDB\ndocuments table")

            with Cluster("Dead-letter queues"):
                intake_dlq = SimpleQueueServiceSqs("intake DLQ")
                extracted_dlq = SimpleQueueServiceSqs("extracted-data DLQ")

            with Cluster("Monitoring and encryption"):
                logs = CloudwatchLogs("CloudWatch Logs")
                traces = XRay("X-Ray traces")
                kms = KeyManagementService("KMS key\n(all PHI stores)")

        # Main flow, numbered in the order it happens.
        patients >> Edge(label="1. open the page", **MAIN_FLOW) >> cdn
        cdn >> Edge(**MAIN_FLOW) >> website
        cdn >> Edge(label="2. ask for an upload link", **MAIN_FLOW) >> api
        api >> Edge(**MAIN_FLOW) >> link
        patients >> Edge(label="3. upload", **MAIN_FLOW) >> bucket
        bucket >> Edge(label="4. new file", **MAIN_FLOW) >> intake
        intake >> Edge(**MAIN_FLOW) >> extract
        extract >> Edge(label="5. read text", forward=True, reverse=True, **MAIN_FLOW) >> textract
        (
            extract
            >> Edge(label="6. map text, check flags", forward=True, reverse=True, **MAIN_FLOW)
            >> bedrock
        )
        extract >> Edge(**MAIN_FLOW) >> extracted
        extracted >> Edge(**MAIN_FLOW) >> save
        save >> Edge(label="7. save", **MAIN_FLOW) >> table

        # Staff review the records in the DynamoDB console. A plain line keeps
        # staff to the right of the table.
        table - Edge(label="8. review", **READ_FLOW) - staff

        # Where failures go.
        extract >> Edge(label="can't be read", **FAILURE_FLOW) >> intake_dlq
        extracted >> Edge(label="can't be saved", **FAILURE_FLOW) >> extracted_dlq

        # Logs, traces and the KMS key apply to every function. Drawn without
        # lines, side by side, to keep the diagram readable.
        logs - Edge(style="invis") - traces - Edge(style="invis") - kms


if __name__ == "__main__":
    draw()
