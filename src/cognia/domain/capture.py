"""T1 capture with durable object staging and atomic receipt/outbox recording."""

import json
from hashlib import sha256
from io import BytesIO
from typing import Callable
from uuid import uuid4

from cognia.contracts.cks import RESULT_VERSION, validate_request, validate_result
from cognia.contracts.ports import (
    AuthorityPort,
    CaptureContext,
    CaptureEvent,
    IdempotencyConflict,
    NotFound,
    RawStorePort,
    SourceOrigin,
    StoredResult,
)


class Capture:
    def __init__(
        self,
        raw_store: RawStorePort,
        authority: AuthorityPort,
        read_registered: Callable[[CaptureContext, str, str, int], bytes],
    ):
        self.raw_store = raw_store
        self.authority = authority
        self.read_registered = read_registered

    def execute(self, request: dict, ctx: CaptureContext) -> dict:
        validate_request("capture", request)
        result = {
            "version": RESULT_VERSION,
            "request_id": request["request_id"],
            "status": "FAILED",
            "snapshot": None,
            "data": None,
            "warnings": [],
            "usage": {"wall_ms": 0, "tokens_measured": None},
            "error": None,
        }
        if (ctx.namespace != request["namespace"] or not ctx.effective_scope_ids
                or not set(ctx.effective_scope_ids).issubset(request["scope_ids"])):
            return self._failed(result, "DENIED", "Capture scope is unavailable.")

        payload = request["payload"]
        key = request["idempotency_key"]
        scope = (ctx.actor_ref, ctx.namespace, "capture")
        # Correlation IDs, deadlines and budgets can change during transport retries.
        encoded = json.dumps([sorted(set(ctx.effective_scope_ids)), payload], sort_keys=True, ensure_ascii=True)
        digest = sha256(encoded.encode("ascii")).hexdigest()

        try:
            with self.authority.unit_of_work(ctx) as unit:
                stored = unit.lookup_idempotency(scope, key)
            if stored is not None:
                return self._replay(stored, digest)

            max_bytes = request["budget"]["max_bytes"]
            if "content_utf8" in payload:
                raw = payload["content_utf8"].encode("utf-8")
                if len(raw) > 1048576:
                    return self._failed(result, "INVALID_REQUEST", "Inline content exceeds the byte limit.")
                origin = SourceOrigin("inline", "", payload["origin_key"])
            else:
                origin = SourceOrigin("path", payload["root_id"], payload["relative_path"])
                raw = self.read_registered(ctx, origin.root_id, origin.key, max_bytes + 1)
            if len(raw) > max_bytes:
                return self._failed(result, "BUDGET_EXHAUSTED", "Source exceeds the byte budget.")

            raw_ref = self.raw_store.put(ctx, sha256(raw).hexdigest(), BytesIO(raw), len(raw))
            with self.authority.unit_of_work(ctx) as unit:
                stored = unit.lookup_idempotency(scope, key)
                if stored is not None:
                    return self._replay(stored, digest)

                source_ref, created = unit.record_capture(origin, raw_ref)
                receipt_ref = {"namespace": ctx.namespace, "kind": "receipt", "id": uuid4().hex, "revision": 1}
                job_id = f"capture-{source_ref['id']}-{source_ref['revision']}"
                result.update(status="ACCEPTED", snapshot=ctx.snapshot, data={
                    "source_ref": source_ref,
                    "capture_receipt_ref": receipt_ref,
                    "job_id": job_id,
                })
                validate_result("capture", result)
                unit.record_idempotency(scope, key, digest, result)
                if created:
                    unit.append_outbox(CaptureEvent(job_id, source_ref))
                unit.commit()
            return result
        except IdempotencyConflict:
            return self._failed(result, "CONFLICT", "Idempotency key is already in use.")
        except NotFound:
            return self._failed(result, "NOT_FOUND", "Source not found.")
        except UnicodeEncodeError:
            return self._failed(result, "INVALID_REQUEST", "Inline content is invalid UTF-8.")

    @staticmethod
    def _replay(stored: StoredResult, digest: str) -> dict:
        if stored.request_digest != digest:
            raise IdempotencyConflict
        warning = {"code": "IDEMPOTENT_REPLAY", "ref": None, "safe_message": "Capture receipt replayed."}
        result = {**stored.result, "warnings": [*stored.result["warnings"], warning]}
        validate_result("capture", result)
        return result

    @staticmethod
    def _failed(result: dict, code: str, message: str) -> dict:
        result.update(status="FAILED", snapshot=None, data=None,
                      error={"code": code, "retryable": False, "safe_message": message})
        validate_result("capture", result)
        return result
