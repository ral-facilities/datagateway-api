from collections import Counter
import io
import xml.etree.ElementTree as ET  # noqa: N817, S405 - only parses this API's own responses

from fastapi.testclient import TestClient
from icat.client import Client
from icat.dumpfile import open_dumpfile
import pytest

from datagateway_api.metadata_selector_api import helpers

INVESTIGATION_1_REQUEST = {
    "id": 1,
    "name": "string",
    "visit_id": "string",
    "title": "string",
    "summary": "string",
}
INVESTIGATION_1_REQUEST_KEYWORDS = [{"id": id_} for id_ in (22, 85, 117, 242, 263, 362, 469, 480, 495)]
INVESTIGATION_1_RELATED_IDS = {
    "dataCollectionInvestigations": [1],
    "samples": [1],
    "investigationGroups": [1],
    "investigationInstruments": [1],
    "studyInvestigations": [1],
    "shifts": [1],
    "fundingReferences": [1],
    "investigationUsers": [1],
    "keywords": [22, 85, 117, 242, 263, 362, 469, 480, 495],
    "datasets": [1, 61],
    "publications": [59, 118, 177],
    "investigationFacilityCycles": [],
    "parameters": [1],
}


def related_ids(investigation: dict) -> dict[str, list[int]]:
    return {
        relationship: [record["id"] for record in investigation[relationship]]
        for relationship in INVESTIGATION_1_RELATED_IDS
    }


class TestInvestigations:
    @pytest.mark.parametrize(
        ["body", "expected_related_ids"],
        [
            pytest.param(INVESTIGATION_1_REQUEST, INVESTIGATION_1_RELATED_IDS, id="omitted lists select everything"),
            pytest.param(
                {
                    **INVESTIGATION_1_REQUEST,
                    "keywords": [{"id": 85}, {"id": 22}],
                    "investigation_users": [],
                    "parameters": [],
                    "publications": [],
                    "funding_references": [],
                    "datasets": [{"id": 61}],
                },
                {
                    **INVESTIGATION_1_RELATED_IDS,
                    "keywords": [22, 85],
                    "investigationUsers": [],
                    "parameters": [],
                    "publications": [],
                    "fundingReferences": [],
                    "datasets": [61],
                },
                id="supplied and empty lists are used as given",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "samples": [], "datasets": [{"id": 1}]},
                {**INVESTIGATION_1_RELATED_IDS, "samples": [1], "datasets": [1]},
                id="samples used by the selected datasets are added",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "samples": [], "datasets": []},
                {**INVESTIGATION_1_RELATED_IDS, "samples": [], "datasets": []},
                id="no samples are added without datasets",
            ),
        ],
    )
    def test_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        expected_related_ids: dict[str, list[int]],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert related_ids(response.json()) == expected_related_ids

    def test_post_investigation_fields(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
    ) -> None:
        source = test_client.get(
            url="/datagateway-api/investigations/1",
            headers=valid_icat_credentials_header,
        ).json()

        response = test_client.post(
            url="/metadata-selector/investigations",
            json={"id": 1, "name": "string", "visit_id": "string"},
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        investigation = response.json()
        assert investigation["name"] == "string"
        assert investigation["visitId"] == "string"
        assert investigation["title"] == source["title"]
        assert investigation["summary"] == source["summary"]
        assert investigation["facility"]["name"] == "LILS"
        assert investigation["type"]["facility"]["name"] == "LILS"

    def test_post_investigation_nests_related_records(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        investigation = response.json()

        assert investigation["investigationUsers"][0]["user"]["name"]
        assert investigation["parameters"][0]["type"]["facility"]["name"] == "LILS"
        assert investigation["samples"][0]["type"]["facility"]["name"] == "LILS"
        assert investigation["fundingReferences"][0]["funding"]["funderName"]
        assert investigation["investigationGroups"][0]["grouping"]["name"]
        assert investigation["investigationInstruments"][0]["instrument"]["facility"]["name"] == "LILS"

        dataset = investigation["datasets"][0]
        assert dataset["type"]["facility"]["name"] == "LILS"
        assert dataset["sample"]["id"] == 1
        assert "type" not in dataset["sample"] and "parameters" not in dataset["sample"]
        assert "type" not in investigation["parameters"][0]["type"]["permissibleStringValues"][0]
        assert "investigation" not in dataset
        assert len(dataset["datafiles"]) == 15
        assert dataset["datafiles"][0]["parameters"][0]["type"]["facility"]["name"] == "LILS"
        assert "dataset" not in dataset["datafiles"][0]

    def test_post_investigation_in_pages_and_batches(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        body = {**INVESTIGATION_1_REQUEST, "keywords": INVESTIGATION_1_REQUEST_KEYWORDS}
        expected = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        ).json()

        monkeypatch.setattr(helpers, "PAGE_SIZE", 4)
        monkeypatch.setattr(helpers, "ID_BATCH_SIZE", 2)
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert response.json() == expected

    @pytest.mark.parametrize(
        ["body", "status_code", "message"],
        [
            pytest.param(
                {
                    **INVESTIGATION_1_REQUEST,
                    "keywords": [{"id": 22}, {"id": 999999}],
                    "samples": [{"id": 2}],
                    "datasets": [{"id": 1}, {"id": 2}],
                },
                400,
                "Not found in investigation 1: samples: 2",
                id="stops at the first list with ids not in the investigation",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "id": 999999},
                404,
                "No result found",
                id="missing investigation",
            ),
        ],
    )
    def test_invalid_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        status_code: int,
        message: str,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == status_code, response.text
        assert response.json() == {"message": message}

    def test_invalid_body_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json={**INVESTIGATION_1_REQUEST, "keywords": [{"id": 22}, {"id": 22}]},
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 422, response.text

    def test_invalid_session_post_investigation(
        self,
        test_client: TestClient,
        bad_credentials_header: dict[str, str],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=bad_credentials_header,
        )
        assert response.status_code == 403, response.text


def ingest_file_records(content: bytes) -> list[ET.Element]:
    return list(ET.fromstring(content).find("data"))  # noqa: S314


class TestInvestigationsXml:
    @pytest.mark.parametrize(
        ["body", "expected_counts"],
        [
            pytest.param(
                INVESTIGATION_1_REQUEST,
                {"investigation": 1, "sample": 1, "dataset": 2, "datafile": 30},
                id="omitted lists select everything",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "samples": [], "datasets": [{"id": 61}]},
                {"investigation": 1, "sample": 1, "dataset": 1, "datafile": 15},
                id="samples used by the selected datasets are added",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "samples": [], "datasets": []},
                {"investigation": 1, "sample": 0, "dataset": 0, "datafile": 0},
                id="no datasets",
            ),
        ],
    )
    def test_post_investigation_xml(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        expected_counts: dict[str, int],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations/xml",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/xml"
        counts = Counter(record.tag for record in ingest_file_records(response.content))
        assert {tag: counts[tag] for tag in expected_counts} == expected_counts

    def test_post_investigation_xml_is_self_contained(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations/xml",
            json={**INVESTIGATION_1_REQUEST, "keywords": [{"id": 22}, {"id": 85}]},
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text

        defined = set()
        for record in ingest_file_records(response.content):
            for element in record.iter():
                assert element.get("ref") is None or element.get("ref") in defined, element.get("ref")
            defined.add(record.get("id"))

        investigation = next(
            record for record in ingest_file_records(response.content) if record.tag == "investigation"
        )
        assert investigation.findtext("name") == "string"
        assert investigation.findtext("visitId") == "string"
        assert investigation.find("facility").get("ref") == "Facility_name-LILS"
        assert [keyword.findtext("name") for keyword in investigation.findall("keywords")] == ["number22", "shoulder85"]

    def test_post_investigation_xml_can_be_read_by_python_icat(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        icat_client: Client,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations/xml",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text

        datasets = []
        with open_dumpfile(icat_client, io.BytesIO(response.content), "XML", "r") as dumpfile:
            for entity in dumpfile.getobjs():
                if entity.BeanName == "Dataset":
                    datasets.append((entity.name, entity.investigation.name, entity.sample.name))
        assert datasets == [("DATASET 1", "string", "SAMPLE 1"), ("DATASET 61", "string", "SAMPLE 1")]

    @pytest.mark.parametrize(
        ["body", "status_code", "message"],
        [
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "samples": [{"id": 2}], "datasets": [{"id": 2}]},
                400,
                "Not found in investigation 1: samples: 2",
                id="stops at the first list with ids not in the investigation",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "id": 999999},
                404,
                "No result found",
                id="missing investigation",
            ),
        ],
    )
    def test_invalid_post_investigation_xml(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        status_code: int,
        message: str,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations/xml",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == status_code, response.text
        assert response.json() == {"message": message}
