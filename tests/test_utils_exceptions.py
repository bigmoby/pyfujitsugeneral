"""Small helpers and exceptions."""

import pytest

from pyfujitsugeneral.exceptions import (
    FGLairBaseException,
    FGLairGeneralException,
    FGLairMethodException,
    FGLairMethodOrDirectionOutOfRangeException,
    FGLairOperationModeNoneException,
    FGLairTemperatureOutOfRangeException,
    FGLairVanePositionNotSupportedException,
)
from pyfujitsugeneral.utils import isBlank, isNotBlank


@pytest.mark.parametrize(
    ("text", "blank"), [(None, True), ("", True), ("  ", True), ("a", False)]
)
def test_blank(text: str | None, blank: bool) -> None:
    """Blank means None, empty or only spaces."""
    assert isBlank(text) is blank
    assert isNotBlank(text) is not blank


def test_exception_with_a_message() -> None:
    """The message is kept and shown."""
    error = FGLairGeneralException("Oops", custom_kwarg=1)

    assert error.message == "Oops"
    assert error.custom_kwarg == 1
    assert str(error) == "FGLairBaseException, Oops "
    assert repr(error) == "FGLairBaseException, Oops "


def test_exception_without_a_message() -> None:
    """Without a message a generic text."""
    error = FGLairGeneralException()

    assert error.message is None
    assert str(error) == "FGLairBaseException has been raised"
    assert repr(error) == "FGLairBaseException has been raised"


@pytest.mark.parametrize(
    ("exception", "message"),
    [
        (FGLairMethodException, "Vane position not supported"),
        (FGLairVanePositionNotSupportedException, "Vane position not supported"),
        (FGLairTemperatureOutOfRangeException, "Temperature out of range!"),
        (FGLairOperationModeNoneException, "operation_mode cannot be None!"),
        (
            FGLairMethodOrDirectionOutOfRangeException,
            "Wrong usage of the method or direction out of range!",
        ),
    ],
)
def test_specific_exceptions(
    exception: type[FGLairBaseException], message: str
) -> None:
    """Each specific exception has its own message."""
    error = exception()

    assert isinstance(error, FGLairBaseException)
    assert error.message == message
