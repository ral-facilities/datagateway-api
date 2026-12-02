from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, PositiveInt, StringConstraints, ValidationInfo

ShortString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class IdRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_: PositiveInt = Field(alias="id")


IdRefs = Annotated[list[IdRef], Field(max_length=10000)] | None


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

    @field_validator("*", mode="after")
    @classmethod
    def validate_unique_ids(cls, value, info: ValidationInfo):
        """Ensures no ID appears more than once in a list of related IDs. Does not mutate `value`."""
        if isinstance(value, list):
            unique_ids = set()
            for id_ref in value:
                if id_ref.id_ in unique_ids:
                    raise ValueError(f"{info.field_name} contains duplicate ids")
                unique_ids.add(id_ref.id_)

        return value
