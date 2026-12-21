"""Create an Azure Blob container for MLflow artifacts if it is missing.

Usage: python ensure_container.py CONTAINER

Authenticates with AZURE_STORAGE_CONNECTION_STRING when set (Azurite),
otherwise with the pod's workload identity through DefaultAzureCredential
and AZURE_STORAGE_ACCOUNT. In Azure, Terraform already creates the
container, so this only confirms access.
"""

import os
import sys
import time

from azure.core.exceptions import AzureError, ResourceExistsError
from azure.storage.blob import BlobServiceClient

name = sys.argv[1]
if "AZURE_STORAGE_CONNECTION_STRING" in os.environ:
    service = BlobServiceClient.from_connection_string(
        os.environ["AZURE_STORAGE_CONNECTION_STRING"]
    )
else:
    from azure.identity import DefaultAzureCredential

    account = os.environ["AZURE_STORAGE_ACCOUNT"]
    service = BlobServiceClient(
        f"https://{account}.blob.core.windows.net", credential=DefaultAzureCredential()
    )

for _attempt in range(30):
    try:
        container = service.get_container_client(name)
        if not container.exists():
            try:
                container.create_container()
                print(f"Created container '{name}'.")
            except ResourceExistsError:
                pass
        else:
            print(f"Container '{name}' is reachable.")
        sys.exit(0)
    except AzureError as exc:
        print(f"Blob Storage not ready ({type(exc).__name__}); retrying.")
        time.sleep(2)

print("Could not reach Blob Storage.", file=sys.stderr)
sys.exit(1)
