"""Optional live read check. Use a test portal with a manually created contact."""

import argparse

from leadflow.config import get_settings
from leadflow.integrations.hubspot import HubSpot

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("test_contact_email")
    args = parser.parse_args()
    cfg = get_settings()
    if not cfg.live_hubspot:
        parser.error("Enable live HubSpot for the test portal first.")
    found = HubSpot(cfg).read([args.test_contact_email])
    if len(found) != 1:
        parser.error("Expected one matching test contact.")
    print("Contact batch lookup succeeded.")
