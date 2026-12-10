from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ProviderAdapter(ABC):
    """Provider-owned implementation of one DRAYN capability."""

    @abstractmethod
    def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        """
        Return the result defined by the adapter's capability.
        """
        raise NotImplementedError
