from importlib import import_module
from importlib.metadata import distribution

PACKAGE_NAME = "knotum-api-client"
README_TITLE = "# knotum API Python Client"
REPOSITORY_URL = "Repository, https://github.com/knotum/api"


def main() -> None:
    client_module = import_module("knotum_api_client")
    endpoint_module = import_module("knotum_api_client.api.system.system_liveness_check")

    client_module.Client(base_url="https://api.example.com")
    client_module.AuthenticatedClient(base_url="https://api.example.com", token="test-token")
    assert callable(endpoint_module.sync)

    package_distribution = distribution(PACKAGE_NAME)
    package_metadata = package_distribution.metadata
    project_urls = package_metadata.get_all("Project-URL") or []
    metadata_text = package_distribution.read_text("METADATA") or ""

    assert package_metadata["Name"] == PACKAGE_NAME
    assert REPOSITORY_URL in project_urls
    assert README_TITLE in metadata_text


if __name__ == "__main__":
    main()
