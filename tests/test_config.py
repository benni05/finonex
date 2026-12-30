import pytest
from pydantic import ValidationError

from account_pool.config import Mode, load_config

from conftest import CONFIG


def write(tmp_path, text):
    path = tmp_path / "account_types.yaml"
    path.write_text(text)
    return path


def test_shipped_config_is_valid():
    config = load_config(CONFIG)
    assert config.types["admin"].mode is Mode.EXCLUSIVE
    assert config.types["readonly"].max_holders == 10


@pytest.mark.parametrize(
    "text",
    [
        "types: {}",
        "types: {a: {mode: unknown}}",
        "types: {a: {mode: exclusive, max_holders: 2}}",
        "types: {a: {mode: shared, max_holders: 0}}",
        "types: {a: {mode: shared, max_holder: 2}}",
    ],
    ids=["no-types", "bad-mode", "cap-on-exclusive", "zero-cap", "typo"],
)
def test_invalid_config_is_rejected(tmp_path, text):
    with pytest.raises(ValidationError):
        load_config(write(tmp_path, text))
