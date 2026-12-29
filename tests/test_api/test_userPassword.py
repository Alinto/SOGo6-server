"""
Schema of POST /password
"""
import pytest
from marshmallow import ValidationError

from app.api.v1.user.schema.userPassword import UserPasswordSchema


def test_values_are_kept_as_typed():
    body = {"password": " a ", "new_password": "\té "}
    assert UserPasswordSchema().load(body) == body
    UserPasswordSchema().load({"password": "a" * 512, "new_password": "b" * 512})


@pytest.mark.parametrize("body", [
    {}, {"password": "a"}, {"password": "", "new_password": "b"}, {"password": "a", "new_password": ""},
    {"password": "a", "new_password": "b" * 513}, {"password": "a", "new_password": "b\x00c"},
    {"password": "a", "new_password": None}, {"password": "a", "new_password": 12345},
    {"password": "a", "new_password": "b", "username": "someone-else"},
])
def test_refused(body):
    with pytest.raises(ValidationError) as e:
        UserPasswordSchema().load(body)
    assert "someone-else" not in str(e.value) and "b\x00c" not in str(e.value)
