import json
import secrets
import time
from itertools import batched
from typing import Any

import httpx

from leadflow.config import Settings
from leadflow.models import Action, Summary

UNKNOWN = "Outcome unknown"
NOT_ATTEMPTED = "Not attempted after an earlier error"


class HubSpot:
    def __init__(self, cfg: Settings):
        self.cfg = cfg
        self.next_call = 0.0

    def post(self, method: str, payload: Summary) -> Summary:
        secret = self.cfg.hubspot_service_key
        if not self.cfg.live_hubspot or not secret or not secret.get_secret_value():
            raise ValueError("Configure HUBSPOT_SERVICE_KEY and enable live HubSpot")
        url = (
            self.cfg.hubspot_base_url.rstrip("/") + "/crm/objects/2026-09/contacts/batch/" + method
        )
        for attempt in range(4):
            time.sleep(max(0, self.next_call - time.monotonic()))
            self.next_call = time.monotonic() + 0.25
            response = httpx.post(
                url,
                headers={"Authorization": "Bearer " + secret.get_secret_value()},
                json=payload,
                timeout=20,
                trust_env=False,
            )
            # HubSpot skips a rate-limited request, so it is always safe to resend.
            # After a server error a create may already have landed, and resending it
            # would turn real successes into conflicts. Only reads and updates retry.
            retry = response.status_code == 429 or (
                response.status_code >= 500 and method != "create"
            )
            if not retry or attempt == 3:
                response.raise_for_status()
                body = dict(response.json())
                if body.get("status", "COMPLETE") != "COMPLETE":
                    raise ValueError("HubSpot batch incomplete. Re-plan before retrying.")
                return body
            wait = float(response.headers.get("retry-after", "0"))
            time.sleep(max(wait, 2**attempt) + secrets.randbelow(500) / 1000)
        raise RuntimeError("Retry limit reached")

    def read(self, emails: list[str]) -> list[Summary]:
        if not self.cfg.live_hubspot:
            file = self.cfg.existing_contacts
            return list(json.loads(file.read_text())) if file else []
        contacts = []
        for batch in batched(sorted(set(emails)), 100):
            result = self.post(
                "read",
                {
                    "inputs": [{"id": email} for email in batch],
                    "idProperty": "email",
                    "properties": sorted(
                        {*self.cfg.properties.values(), "leadflow_event", "leadflow_run_id"}
                    ),
                },
            )
            errors = result.get("errors", [])
            if result.get("numErrors", len(errors)) > len(errors) or any(
                err.get("category") not in ("OBJECT_NOT_FOUND", "NOT_FOUND") for err in errors
            ):
                raise ValueError("Incomplete HubSpot lookup. Check permissions and properties.")
            for row in result["results"]:
                if not row.get("id") or not row["properties"].get("email"):
                    raise ValueError("Missing contact identity in HubSpot response")
                if row["properties"]["email"].lower() not in batch:
                    raise ValueError(
                        "HubSpot returned an alternate address. Check contact aliases before planning."
                    )
                contacts.append(row)
        return contacts

    def write(self, actions: list[Action]) -> dict[str, str]:
        """Write batches and return failures by lead ID.

        Stops at the first unexpected error instead of raising, so the caller can
        record which batches landed. The batch in flight has an unknown outcome and
        later batches are not attempted.
        """
        failures: dict[str, str] = {}
        groups = [
            (operation, group)
            for operation in ("create", "update")
            for group in batched([a for a in actions if a.action == operation], 100)
        ]
        for index, (operation, group) in enumerate(groups):
            inputs: list[dict[str, Any]] = []
            for item in group:
                record: Summary = {
                    "properties": item.properties,
                    "objectWriteTraceId": item.lead_id,
                }
                if item.record_id:
                    record["id"] = item.record_id
                inputs.append(record)
            try:
                result = self.post(operation, {"inputs": inputs})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (400, 409, 422):
                    failures.update({a.lead_id: exc.response.text[:500] for a in group})
                    continue
                error = f"HTTP {exc.response.status_code}"
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                error = type(exc).__name__
            else:
                failures.update(self.unconfirmed(operation, group, result))
                continue
            failures.update(
                {a.lead_id: f"{UNKNOWN} after {error}. Check HubSpot first." for a in group}
            )
            failures.update(
                {a.lead_id: NOT_ATTEMPTED for _, rest in groups[index + 1 :] for a in rest}
            )
            break
        return failures

    @staticmethod
    def unconfirmed(operation: str, group: tuple[Action, ...], result: Summary) -> dict[str, str]:
        failures = {}
        succeeded = {
            str(r["id"]) if operation == "update" else str(r["properties"]["email"]).lower()
            for r in result.get("results", [])
        }
        errors = result.get("errors", [])
        for action in group:
            if (action.record_id or action.email) not in succeeded:
                failures[action.lead_id] = next(
                    (
                        str(e.get("message"))
                        for e in errors
                        if action.lead_id in str(e.get("context", ""))
                    ),
                    str(errors or "Unconfirmed batch result")[:500],
                )
        return failures
