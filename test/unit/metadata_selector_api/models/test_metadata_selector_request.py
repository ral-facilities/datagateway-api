from pydantic import ValidationError
import pytest

from datagateway_api.metadata_selector_api.models.request.metadata_selector_request import MetadataSelectorRequest

INVESTIGATION = {"id": 1, "name": "string", "visit_id": "string"}
RELATED_LIST_FIELDS = [
    name for name in MetadataSelectorRequest.model_fields if name not in ("id_", "name", "visit_id", "title", "summary")
]


class TestMetadataSelectorRequest:
    @pytest.mark.parametrize("field_name", RELATED_LIST_FIELDS)
    def test_duplicate_ids(self, field_name: str) -> None:
        with pytest.raises(ValidationError, match=f"{field_name} contains duplicate ids"):
            MetadataSelectorRequest.model_validate({**INVESTIGATION, field_name: [{"id": 1}, {"id": 1}]})

    def test_unique_ids(self) -> None:
        request = MetadataSelectorRequest.model_validate(
            {**INVESTIGATION, **{field_name: [{"id": 1}, {"id": 2}] for field_name in RELATED_LIST_FIELDS}},
        )
        assert [id_ref.id_ for id_ref in request.investigation_users] == [1, 2]
