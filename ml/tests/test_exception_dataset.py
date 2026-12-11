import json

import pytest
from ml.exception_dataset import CATEGORIES, build_dataset, render_prompt
from ml.exception_schema import ExceptionInterpretation


def test_exception_dataset_is_balanced_and_schema_valid() -> None:
    examples = build_dataset(per_category=6, seed=31)

    assert len(examples) == len(CATEGORIES) * 6
    assert {row["target"]["category"] for row in examples} == set(CATEGORIES)
    for row in examples:
        ExceptionInterpretation.model_validate(row["target"])
        prompt = render_prompt(row["evidence"])
        assert '"category"' not in json.loads(
            prompt.split("Evidence: ", 1)[1].split("<|im_end|>", 1)[0]
        )


def test_output_schema_rejects_unknown_categories_and_extra_fields() -> None:
    example = build_dataset(per_category=1, seed=37)[0]["target"]
    invalid = {**example, "unapproved_field": "extra"}

    with pytest.raises(ValueError):
        ExceptionInterpretation.model_validate(invalid)
