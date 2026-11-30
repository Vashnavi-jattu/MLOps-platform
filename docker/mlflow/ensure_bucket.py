"""Create the MLflow artifact bucket if it does not exist yet.

Runs before the MLflow server starts. Retries briefly because the object
store may still be finishing start-up when this container begins.
"""

import os
import sys
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError

bucket = os.environ["MLFLOW_ARTIFACT_BUCKET"]
client = boto3.client("s3", endpoint_url=os.environ["MLFLOW_S3_ENDPOINT_URL"])

for _attempt in range(30):
    try:
        existing = {item["Name"] for item in client.list_buckets().get("Buckets", [])}
        if bucket not in existing:
            client.create_bucket(Bucket=bucket)
            print(f"Created artifact bucket '{bucket}'.")
        else:
            print(f"Artifact bucket '{bucket}' already exists.")
        sys.exit(0)
    except (BotoCoreError, ClientError) as exc:
        print(f"Object store not ready ({type(exc).__name__}); retrying.")
        time.sleep(2)

print("Could not reach the object store.", file=sys.stderr)
sys.exit(1)
