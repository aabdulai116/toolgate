# Rate limits

The public API allows 60 requests per minute per key.
Clients that go over get HTTP 429 and should back off.
