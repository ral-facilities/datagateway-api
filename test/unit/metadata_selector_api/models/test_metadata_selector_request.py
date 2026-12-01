from pydantic import ValidationError
import pytest

from datagateway_api.metadata_selector_api.models.request.metadata_selector_request import (
    MetadataSelectorRequest,
    RELATED_ENTITIES,
)

INVESTIGATION = {"id": 1, "name": "string", "visit_id": "string"}


class TestMetadataSelectorRequest:
    def test_related_entities_match_investigation_fields(self) -> None:
        assert set(RELATED_ENTITIES) <= set(MetadataSelectorRequest.model_fields)

    @pytest.mark.parametrize("field_name", RELATED_ENTITIES)
    def test_duplicate_related_ids(self, field_name: str) -> None:
        with pytest.raises(ValidationError, match=f"{field_name} contains duplicate ids"):
            MetadataSelectorRequest.model_validate(
                {**INVESTIGATION, field_name: [{"id": 1}, {"id": 1}]},
            )
