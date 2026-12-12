# Copyright (c) Microsoft Corporation.
# Licensed under the MIT license.

"""Strongly-typed projection of an observation source's identifier."""

from __future__ import annotations

from typing import Annotated

from pyrit.models.identifiers.component_identifier import ComponentIdentifier
from pyrit.models.identifiers.converter_identifier import (  # noqa: TC001
    ConverterIdentifier,  # runtime-required by Pydantic field annotations
)
from pyrit.models.identifiers.evaluation_markers import Evaluate


class ObservationSourceIdentifier(ComponentIdentifier):
    """
    Strongly-typed projection of the identifier of what acquired an ``Observation``.

    That is an ``ObservationSource``, or the judging scorer for the judgments it retains. Their
    settings stay in ``params``, and clients such as a trace client stay in ``children``. The one
    child with an identifier table of its own is promoted: ``message_program_converter``, the
    converter a ``ProgramExecutionSource`` uses to select the program in a message.
    """

    #: Converter that selects the program in a scored message, for a program execution source.
    message_program_converter: Annotated[ConverterIdentifier | None, Evaluate.Include()] = None
