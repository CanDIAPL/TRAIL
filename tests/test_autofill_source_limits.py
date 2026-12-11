from email.message import Message
from io import BytesIO
import unittest
from urllib.error import HTTPError

from trail.autofill_sources import AutofillError, source_errors


class GithubSourceLimitTests(unittest.TestCase):
    def test_source_rate_limit_is_not_an_access_failure(self):
        cases = [
            (403, {"X-RateLimit-Remaining": "0"}, "source_rate_limited", 429),
            (403, {"Retry-After": "65"}, "source_rate_limited", 429),
            (429, {}, "source_rate_limited", 429),
            (403, {"X-RateLimit-Remaining": "12"}, "repository_not_authorized", 403),
            (403, {"Retry-After": "invalid upstream value"}, "repository_not_authorized", 403),
            (401, {"X-RateLimit-Remaining": "0"}, "repository_not_authorized", 403),
            (404, {"X-RateLimit-Remaining": "0"}, "repository_not_authorized", 403),
            (502, {}, "source_upstream_error", 503),
        ]
        for status, headers, expected_code, expected_status in cases:
            with self.subTest(status=status, headers=headers):
                response_headers = Message()
                for key, value in headers.items():
                    response_headers[key] = value
                upstream_body = BytesIO(b"private upstream details")
                failure = HTTPError("https://example.invalid/private", status, "private upstream details",
                                    response_headers, upstream_body)
                with self.assertRaises(AutofillError) as caught, source_errors():
                    raise failure
                self.assertEqual(caught.exception.code, expected_code)
                self.assertEqual(caught.exception.status, expected_status)
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(upstream_body.tell(), 0)
