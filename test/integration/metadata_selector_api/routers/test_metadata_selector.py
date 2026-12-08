from collections import Counter
import io
import logging
import xml.etree.ElementTree as ET  # noqa: N817, S405 - only parses this API's own responses

from fastapi.testclient import TestClient
from icat.client import Client
from icat.dumpfile import open_dumpfile
from icat.exception import (
    DataConsistencyError,
    ICATInternalError,
    ICATPrivilegesError,
    ICATSessionError,
    ICATValidationError,
)
from icat.query import Query
import pytest

from datagateway_api.metadata_selector_api import ingest_file

INVESTIGATION_1_REQUEST = {
    "id": 1,
    "name": "string",
    "visit_id": "string",
    "title": "string",
    "summary": "string",
}


def ingest_file_records(content: bytes) -> list[ET.Element]:
    return list(ET.fromstring(content).find("data"))  # noqa: S314


class TestInvestigations:
    @pytest.mark.parametrize(
        ["body", "expected_counts"],
        [
            pytest.param(
                INVESTIGATION_1_REQUEST,
                {"investigation": 1, "dataset": 2, "datafile": 30},
                id="omitted lists select everything",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "datasets": [{"id": 61}]},
                {"investigation": 1, "dataset": 1, "datafile": 15},
                id="selected datasets",
            ),
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "datasets": []},
                {"investigation": 1, "dataset": 0, "datafile": 0},
                id="no datasets",
            ),
        ],
    )
    def test_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        expected_counts: dict[str, int],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/xml"
        counts = Counter(record.tag for record in ingest_file_records(response.content))
        assert {tag: counts[tag] for tag in expected_counts} == expected_counts

    def test_post_investigation_is_self_contained(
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
        records = ingest_file_records(response.content)

        keys = [record.get("id") for record in records if record.get("id")]
        assert len(keys) == len(set(keys))
        defined = set()
        for record in records:
            for element in record.iter():
                assert element.get("ref") is None or element.get("ref") in defined, element.get("ref")
            defined.add(record.get("id"))

        investigation = next(record for record in records if record.tag == "investigation")
        assert investigation.findtext("name") == "string"
        assert investigation.findtext("visitId") == "string"
        assert investigation.find("facility").get("ref") == "Facility_name-LILS"
        assert len(investigation.findall("investigationUsers")) == 1

    def test_post_investigation_can_be_read_by_python_icat(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        icat_client: Client,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text

        datasets = []
        with open_dumpfile(icat_client, io.BytesIO(response.content), "XML", "r") as dumpfile:
            for entity in dumpfile.getobjs():
                if entity.BeanName == "Dataset":
                    datasets.append((entity.name, entity.investigation.name))
        assert datasets == [("DATASET 1", "string"), ("DATASET 61", "string")]

    def test_post_investigation_records_source_ids(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        icat_client: Client,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        records = ingest_file_records(response.content)

        source_id_types = {
            record.findtext("name"): record
            for record in records
            if record.tag == "parameterType" and record.findtext("name").startswith("source_")
        }
        for name, applicable_field in [
            ("source_investigation_id", "applicableToInvestigation"),
            ("source_dataset_id", "applicableToDataset"),
            ("source_datafile_id", "applicableToDatafile"),
        ]:
            parameter_type = source_id_types[name]
            assert parameter_type.findtext("units") == "N/A"
            assert parameter_type.findtext("valueType") == "NUMERIC"
            assert parameter_type.findtext(applicable_field) == "true"
            assert parameter_type.find("facility").get("ref") == "Facility_name-LILS"

        def source_ids(tag: str, type_name: str) -> list[tuple[str, int]]:
            return sorted(
                (record.findtext("name"), int(parameter.findtext("numericValue")))
                for record in records
                if record.tag == tag
                for parameter in record.findall("parameters")
                if parameter.find("type").get("ref") == source_id_types[type_name].get("id")
            )

        assert source_ids("investigation", "source_investigation_id") == [("string", 1)]
        source_datasets = icat_client.search(Query(icat_client, "Dataset", conditions={"investigation.id": "= 1"}))
        assert source_ids("dataset", "source_dataset_id") == sorted((d.name, d.id) for d in source_datasets)
        source_datafiles = icat_client.search(
            Query(icat_client, "Datafile", conditions={"dataset.investigation.id": "= 1"}),
        )
        assert source_ids("datafile", "source_datafile_id") == sorted((d.name, d.id) for d in source_datafiles)
        assert icat_client.search("SELECT COUNT(p) FROM ParameterType p WHERE p.name LIKE 'source%'") == [0]

    def test_post_investigation_selects_users_and_always_copies_instruments(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json={**INVESTIGATION_1_REQUEST, "investigation_users": []},
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        investigation = next(
            record for record in ingest_file_records(response.content) if record.tag == "investigation"
        )
        assert investigation.findall("investigationUsers") == []
        assert len(investigation.findall("investigationInstruments")) == 1

    def test_post_investigation_in_batches_and_chunks(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        expected = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )

        monkeypatch.setattr(ingest_file, "ID_BATCH_SIZE", 2)
        monkeypatch.setattr(ingest_file, "SEARCH_CHUNK_SIZE", 4)
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert [ET.tostring(record) for record in ingest_file_records(response.content)] == [
            ET.tostring(record) for record in ingest_file_records(expected.content)
        ]

    @pytest.mark.parametrize(
        ["body", "status_code", "message"],
        [
            pytest.param(
                {**INVESTIGATION_1_REQUEST, "investigation_users": [{"id": 999999}], "datasets": [{"id": 2}]},
                400,
                "Not found in investigation 1: investigation_users: 999999",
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
            json={**INVESTIGATION_1_REQUEST, "datasets": [{"id": 1}, {"id": 1}]},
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

    @pytest.mark.parametrize(
        ["error", "status_code", "message"],
        [
            pytest.param(
                DataConsistencyError("Required relation 'facility' not present in Instrument"),
                500,
                "Required relation 'facility' not present in Instrument",
                id="data consistency error",
            ),
            pytest.param(ICATValidationError("Invalid query"), 500, "Invalid query", id="validation error"),
            pytest.param(
                ICATInternalError("SQL error in table X"),
                500,
                "Python ICAT error",
                id="internal error hidden",
            ),
            pytest.param(ICATPrivilegesError("No read access"), 403, "No read access", id="privileges error"),
            pytest.param(ICATSessionError("Session expired"), 403, "Session expired", id="session error"),
        ],
    )
    def test_icat_error_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        status_code: int,
        message: str,
    ) -> None:
        def raise_error(*args, **kwargs):
            raise error

        monkeypatch.setattr(ingest_file, "search_records", raise_error)
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=INVESTIGATION_1_REQUEST,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == status_code, response.text
        assert response.json() == {"message": message}


class TestSearchRecords:
    def test_chunks_are_halved_when_icat_returns_too_many_entities(
        self,
        icat_client: Client,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        monkeypatch.setattr(ingest_file, "SEARCH_CHUNK_SIZE", 5000)
        dataset_ids = icat_client.search(Query(icat_client, "Dataset", attributes="id"))

        datafiles = ingest_file.search_records(
            icat_client,
            "Datafile",
            "dataset.id",
            dataset_ids,
            includes=["dataset", "datafileFormat.facility", "parameters.type.facility"],
        )

        datafile_ids = [datafile.id for datafile in datafiles]
        assert len(datafile_ids) == len(set(datafile_ids)) == icat_client.search("SELECT COUNT(d) FROM Datafile d")[0]
        assert "Too many entities for one Datafile chunk" in caplog.text

    def test_source_id_parameters_replace_those_from_an_earlier_copy(self, icat_client: Client) -> None:
        investigation = icat_client.search(
            Query(icat_client, "Investigation", conditions={"id": "= 1"}, includes={"facility", "parameters.type"}),
        )[0]
        earlier_type = icat_client.new(
            "ParameterType",
            id=999999,
            name="source_investigation_id",
            units="N/A",
            valueType="NUMERIC",
            facility=investigation.facility,
        )
        investigation.parameters.append(
            icat_client.new("InvestigationParameter", type=earlier_type, numericValue=12345),
        )

        new_types = ingest_file.add_source_id_parameters(
            icat_client,
            investigation.facility,
            {"Investigation": [investigation], "Dataset": [], "Datafile": []},
            [earlier_type],
        )

        assert sorted(parameter_type.name for parameter_type in new_types) == [
            "source_datafile_id",
            "source_dataset_id",
        ]
        source_parameters = [p for p in investigation.parameters if p.type.name == "source_investigation_id"]
        assert [(p.type.id, p.numericValue) for p in source_parameters] == [(999999, 1)]

    @pytest.mark.parametrize("field_name", ["samples", "keywords", "parameters", "publications"])
    def test_relationships_that_cannot_be_selected_are_rejected(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        field_name: str,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json={**INVESTIGATION_1_REQUEST, field_name: [{"id": 1}]},
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 422, response.text
