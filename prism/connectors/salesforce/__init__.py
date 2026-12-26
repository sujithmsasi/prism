"""Salesforce: sign in with OAuth 2.0, list the org's objects and describe them (D110)."""

from prism.connectors.salesforce.auth import DEMO_HOST, FLOWS, PASSWORD_FLOW_RETIRES, SECRET_FIELDS, Credentials, \
    SalesforceAuthError
from prism.connectors.salesforce.client import SalesforceError, SalesforceSession, forget_tokens

__all__ = ["DEMO_HOST", "FLOWS", "PASSWORD_FLOW_RETIRES", "SECRET_FIELDS", "Credentials", "SalesforceAuthError",
           "SalesforceError", "SalesforceSession", "forget_tokens"]
