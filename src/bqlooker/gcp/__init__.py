"""Everything that talks to Google Cloud, behind one narrow interface.

The rest of the package depends only on the :class:`~bqlooker.gcp.gateway.BigQueryGateway`
protocol, never on ``google.cloud`` directly. That keeps the planning and document-
generation logic testable without credentials, and it means an unavailable or renamed
Google API breaks in exactly one place.
"""

from .gateway import BigQueryGateway, DatasetState
from .memory import InMemoryBigQueryGateway

__all__ = ["BigQueryGateway", "DatasetState", "InMemoryBigQueryGateway"]
