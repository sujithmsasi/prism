"""REST API connector: any HTTP API that returns JSON (D176, D177).

connection  the address and the sign-in, kept as a secret
client      calls: sign-in, waiting, trying again, one server only
pages       page after page of records
reader      records to the raw text values staging types
mock_api    PRISM's demo API, with synthetic booking times
"""

from prism.connectors.rest_api.client import RestApiError, RestSession, SignInRefused
from prism.connectors.rest_api.connection import DEMO_URL, FLOWS, Connection, ConnectionInvalid

__all__ = ["DEMO_URL", "FLOWS", "Connection", "ConnectionInvalid", "RestApiError", "RestSession", "SignInRefused"]
