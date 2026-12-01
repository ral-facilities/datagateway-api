from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

RELATED_ENTITIES = {
    "data_collection_investigations": "DataCollectionInvestigation",
    "samples": "Sample",
    "investigation_groups": "InvestigationGroup",
    "investigation_instruments": "InvestigationInstrument",
    "study_investigations": "StudyInvestigation",
    "shifts": "Shift",
    "funding_references": "InvestigationFunding",
    "investigation_users": "InvestigationUser",
    "keywords": "Keyword",
    "datasets": "Dataset",
    "publications": "Publication",
    "investigation_facility_cycles": "InvestigationFacilityCycle",
    "parameters": "InvestigationParameter",
}

ShortString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class IdRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_: PositiveInt = Field(alias="id")


IdRefs = Annotated[list[IdRef], Field(max_length=10000)] | None


def _check_unique_ids(field_name: str, id_refs: list[IdRef] | None) -> None:
    if id_refs is not None and len({id_ref.id_ for id_ref in id_refs}) != len(id_refs):
        raise ValueError(f"{field_name} contains duplicate ids")


class MetadataSelectorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_: PositiveInt = Field(alias="id")
    name: ShortString
    visit_id: ShortString
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None
    data_collection_investigations: IdRefs = None
    samples: IdRefs = None
    investigation_groups: IdRefs = None
    investigation_instruments: IdRefs = None
    study_investigations: IdRefs = None
    shifts: IdRefs = None
    funding_references: IdRefs = None
    investigation_users: IdRefs = None
    keywords: IdRefs = None
    datasets: IdRefs = None
    publications: IdRefs = None
    investigation_facility_cycles: IdRefs = None
    parameters: IdRefs = None

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> Self:
        for field_name in RELATED_ENTITIES:
            _check_unique_ids(field_name, getattr(self, field_name))
        return self
