"""Output schema for form 283 - keys, nesting and order exactly as in the assignment README.

Every field is a required string so the strict json_schema sent to Azure OpenAI forces the
model to emit every key; "" means "not present / not extractable".
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# Checkbox fields: the options are printed on the form (in Hebrew, whatever language the form is
# filled in), so the value is one of the printed labels or "" when nothing is ticked. Enforcing
# this in the strict schema is more reliable than asking for it in the prompt.
Gender = Literal["זכר", "נקבה", ""]
HealthFund = Literal["כללית", "מאוחדת", "מכבי", "לאומית", "הנפגע אינו חבר בקופת חולים", ""]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DateParts(_Strict):
    day: str
    month: str
    year: str


class Address(_Strict):
    street: str
    houseNumber: str
    entrance: str
    apartment: str
    city: str
    postalCode: str
    poBox: str


class MedicalInstitutionFields(_Strict):
    healthFundMember: HealthFund
    natureOfAccident: str
    medicalDiagnoses: str


class Form283(_Strict):
    lastName: str
    firstName: str
    idNumber: str
    gender: Gender
    dateOfBirth: DateParts
    address: Address
    landlinePhone: str
    mobilePhone: str
    jobType: str
    dateOfInjury: DateParts
    timeOfInjury: str
    accidentLocation: str
    accidentAddress: str
    accidentDescription: str
    injuredBodyPart: str
    signature: str
    formFillingDate: DateParts
    formReceiptDateAtClinic: DateParts
    medicalInstitutionFields: MedicalInstitutionFields

    @classmethod
    def empty(cls) -> "Form283":
        return cls.model_validate(_empty_like(cls))


class ExtractionResponse(_Strict):
    """What the LLM returns: the form plus the fields it was unsure about (shown as warnings)."""

    form: Form283
    uncertain_fields: list[str] = Field(
        description="Dotted paths of fields whose value was ambiguous or hard to read, e.g. 'dateOfBirth.year'."
    )


def _empty_like(model: type[BaseModel]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, info in model.model_fields.items():
        ann = info.annotation
        out[name] = _empty_like(ann) if isinstance(ann, type) and issubclass(ann, BaseModel) else ""
    return out


def leaf_paths(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Flatten nested dicts to {'address.city': '...'}; used by validation and eval."""
    flat: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(leaf_paths(value, path))
        else:
            flat[path] = value
    return flat
