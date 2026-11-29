from typing import Annotated

from pydantic import BaseModel, ConfigDict, FiniteFloat, StringConstraints

code_field = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class OpenSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: code_field
    reel: code_field
    readings: dict


class AddReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: code_field
    band: int
    value: FiniteFloat


class AdjudicateReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: code_field
    reading_id: int


class EstimateSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: code_field


class SaveEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: code_field
    token: code_field


class SealSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: code_field
