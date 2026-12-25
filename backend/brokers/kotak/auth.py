"""Establish supervised Kotak SDK sessions through the existing IPv4 transport."""

import os

from backend.brokers.kotak.client import KotakGateway, LiveCheckError
from backend.brokers.kotak.credentials import local_credential, secret


def authenticate(totp=None):
    os.environ["NEO_LOG_LEVEL"] = "NOLOG"
    os.environ["NEO_LOG_FILE_ENABLED"] = "false"
    from httpx import HTTPTransport
    from neo_api_client import NeoAPI
    from neo_api_client.logger import setup_logging

    setup_logging(level="NOLOG", file_level="NOLOG", file_enabled=False)

    allow_prompt = totp is None
    token = local_credential("NEO_CONSUMER_KEY", "Kotak application token: ", allow_prompt=allow_prompt)
    mobile = local_credential("NEO_MOBILE_NUMBER", "Registered mobile with country code: ", allow_prompt=allow_prompt)
    account = local_credential("NEO_UCC", "Kotak UCC: ", allow_prompt=allow_prompt)
    transport = HTTPTransport(local_address="0.0.0.0", retries=0)
    client = NeoAPI(consumer_key=token, environment="prod", transport=transport)
    http = client.api_client.rest_client.session
    http.follow_redirects = False
    try:
        mpin = local_credential("NEO_MPIN", "Kotak MPIN: ", allow_prompt=allow_prompt)
        login = client.totp_login(mobile_number=mobile, ucc=account,
                                  totp=secret("Current Kotak TOTP: ") if totp is None else totp)
        if not isinstance(login, dict) or login.get("data", {}).get("status") != "success":
            raise LiveCheckError("Kotak did not accept the TOTP login.")
        validation = client.totp_validate(mpin=mpin)
        if not isinstance(validation, dict) or validation.get("data", {}).get("status") != "success":
            raise LiveCheckError("Kotak did not validate the session.")
        return KotakGateway(client), account
    except BaseException:
        http.close()
        raise
