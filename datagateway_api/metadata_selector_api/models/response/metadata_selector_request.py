from pydantic import BaseModel, Field


class IdRef(BaseModel):
    id_: int = Field(alias="id")


class MetadataSelectorResponse(BaseModel):
    id_: int = Field(alias="id")
    name: str
    visit_id: str
    title: str | None = None
    summary: str | None = None
    data_collection_investigations: list[IdRef] | None = None
    samples: list[IdRef] | None = None
    investigation_groups: list[IdRef] | None = None
    investigation_instruments: list[IdRef] | None = None
    study_investigations: list[IdRef] | None = None
    shifts: list[IdRef] | None = None
    funding_references: list[IdRef] | None = None
    investigation_users: list[IdRef] | None = None
    keywords: list[IdRef] | None = None
    datasets: list[IdRef] | None = None
    publications: list[IdRef] | None = None
    investigation_facility_cycles: list[IdRef] | None = None
    parameters: list[IdRef] | None = None
