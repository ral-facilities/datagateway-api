from fastapi.testclient import TestClient
import pytest

INVESTIGATION_1_REQUEST = {
    "id": 1,
    "name": "string",
    "visit_id": "string",
    "title": "string",
    "summary": "string",
}
INVESTIGATION_1_SELECTION = {
    "id": 1,
    "name": "string",
    "visit_id": "string",
    "title": "string",
    "summary": "string",
    "data_collection_investigations": [{"id": 1}],
    "samples": [{"id": 1}],
    "investigation_groups": [{"id": 1}],
    "investigation_instruments": [{"id": 1}],
    "study_investigations": [{"id": 1}],
    "shifts": [{"id": 1}],
    "funding_references": [{"id": 1}],
    "investigation_users": [{"id": 1}],
    "keywords": [
        {"id": 22},
        {"id": 85},
        {"id": 117},
        {"id": 242},
        {"id": 263},
        {"id": 362},
        {"id": 469},
        {"id": 480},
        {"id": 495},
    ],
    "datasets": [{"id": 1}, {"id": 61}],
    "publications": [{"id": 59}, {"id": 118}, {"id": 177}],
    "investigation_facility_cycles": [],
    "parameters": [{"id": 1}],
}


class TestInvestigations:
    @pytest.mark.parametrize(
        ["body", "expected_body"],
        [
            pytest.param(INVESTIGATION_1_REQUEST, INVESTIGATION_1_SELECTION, id="omitted lists select everything"),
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
                    **INVESTIGATION_1_SELECTION,
                    "keywords": [{"id": 85}, {"id": 22}],
                    "investigation_users": [],
                    "parameters": [],
                    "publications": [],
                    "funding_references": [],
                    "datasets": [{"id": 61}],
                },
                id="supplied and empty lists are used as given",
            ),
        ],
    )
    def test_post_investigation(
        self,
        test_client: TestClient,
        valid_icat_credentials_header: dict[str, str],
        body: dict,
        expected_body: dict,
    ) -> None:
        response = test_client.post(
            url="/metadata-selector/investigations",
            json=body,
            headers=valid_icat_credentials_header,
        )
        assert response.status_code == 200, response.text
        assert response.json() == expected_body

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
