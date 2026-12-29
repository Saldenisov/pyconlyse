"""Short-lived VD2 start receipts for reconciliation after a lost HTTP response.

The acquisition itself is process-local. Missing/evicted receipts (including
after a Web restart) are unknown, never permission to replay a start. Only
request IDs and job IDs are retained, never the sample or voice recording.
"""

from collections import OrderedDict
from functools import wraps
import re
from threading import Lock

from flask import jsonify, make_response, request


class StartReceipts:
    def __init__(self, limit=1024):
        self._lock = Lock()
        self._recent = OrderedDict()
        self._limit = limit

    def lookup(self, kind, request_id):
        with self._lock:
            route, status, job_id = self._recent.get(request_id, (None, "unknown", None))
        if route != kind:
            status, job_id = "unknown", None
        response = jsonify(success=True, status=status, job_id=job_id)
        response.cache_control.no_store = True
        return response

    def track(self, kind):
        """Run inside the existing VD2 mutation guard. GET never takes that guard."""
        def decorate(start):
            @wraps(start)
            def tracked(*args, **kwargs):
                payload = request.get_json(silent=True)
                if not isinstance(payload, dict) or "request_id" not in payload:
                    return start(*args, **kwargs)
                key = payload["request_id"]
                if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
                    return jsonify(success=False, error="Invalid VD2 start request ID"), 400

                with self._lock:
                    if key in self._recent:
                        return jsonify(success=False, code="VD2_START_ALREADY_SEEN",
                                       error="Check the previous VD2 start before continuing."), 409
                    # Starts are serialized by the acquisition owner. Never evict
                    # an in-flight operation even if that policy later changes.
                    if len(self._recent) >= self._limit:
                        old = next((k for k, v in self._recent.items() if v[1] != "pending"), None)
                        if old is None:
                            return jsonify(success=False, error="VD2 start in progress"), 409
                        del self._recent[old]
                    self._recent[key] = (kind, "pending", None)

                status, job_id = "unknown", None
                try:
                    response = make_response(start(*args, **kwargs))
                    if response.status_code == 428:
                        # Hardware approval challenge. The approved request
                        # must pass through the full authorization path again.
                        status = "challenge"
                    elif 400 <= response.status_code < 500:
                        status = "rejected"
                    elif 200 <= response.status_code < 300:
                        body = response.get_json()
                        job = body.get("measurement") if kind == "paired" else body
                        if body.get("success") is True and isinstance(job, dict) and job.get("job_id"):
                            status, job_id = "accepted", job["job_id"]
                    return response
                finally:
                    with self._lock:
                        if status == "challenge":
                            del self._recent[key]
                        else:
                            self._recent[key] = (kind, status, job_id)
            return tracked
        return decorate
