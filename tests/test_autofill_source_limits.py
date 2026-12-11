from email.message import Message
from io import BytesIO
from urllib.error import HTTPError

import pytest

from trail.autofill_sources import AutofillError, source_errors


@pytest.mark.parametrize(("status", "headers", "expected_code", "expected_status"), [
    (403, {"X-RateLimit-Remaining": "0"}, "source_rate_limited", 429),
    (403, {"Retry-After": "65"}, "source_rate_limited", 429),
    (429, {}, "source_rate_limited", 429),
    (403, {"X-RateLimit-Remaining": "12"}, "repository_not_authorized", 403),
    (403, {"Retry-After": "invalid upstream value"}, "repository_not_authorized", 403),
    (401, {"X-RateLimit-Remaining": "0"}, "repository_not_authorized", 403),
    (404, {"X-RateLimit-Remaining": "0"}, "repository_not_authorized", 403),
    (502, {}, "source_upstream_error", 503),
])
def test_source_rate_limit_is_not_an_access_failure(status, headers, expected_code, expected_status):
    response_headers = Message()
    for key, value in headers.items():
        response_headers[key] = value
    upstream_body = BytesIO(b"private upstream details")
    failure = HTTPError("https://example.invalid/private", status, "private upstream details",
                        response_headers, upstream_body)
    with pytest.raises(AutofillError) as caught, source_errors():
        raise failure
    assert caught.value.code == expected_code
    assert caught.value.status == expected_status
    assert "private" not in str(caught.value)
    assert upstream_body.tell() == 0
