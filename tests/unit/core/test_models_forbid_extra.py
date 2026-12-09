from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from .factories import SAMPLES


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: type(s).__name__)
def test_unknown_field_rejected(sample: BaseModel) -> None:
    data = sample.model_dump(mode="json")
    data["bilinmeyen_alan"] = 1
    with pytest.raises(ValidationError, match="bilinmeyen_alan"):
        type(sample).model_validate(data)


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: type(s).__name__)
def test_frozen(sample: BaseModel) -> None:
    field = next(iter(type(sample).model_fields))
    with pytest.raises(ValidationError):
        setattr(sample, field, getattr(sample, field))
