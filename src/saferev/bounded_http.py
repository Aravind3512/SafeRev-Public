"""Output-capped content decoding for current HTTP boundaries; no network on import."""

import zlib
from collections.abc import Iterable, Iterator

import httpx

BLOCK = 65_536


class DecodedLimitError(httpx.DecodingError):
    """Output budget exhausted; retain the bounded prefix as a failed partial."""


def decode_chunks(chunks: Iterable[bytes], encoding: str, limit: int) -> Iterator[bytes]:
    """Bound each decoder output before allocation and require a complete encoding.

    Only identity, gzip and zlib-wrapped deflate are supported. Concatenated streams,
    trailing bytes and encoding chains fail explicitly. Already allocated transport
    chunks remain the transport's responsibility; output buffers are capped here.
    """
    if limit < 0:
        raise ValueError("Decoded byte limit must be nonnegative")
    encoding = encoding.strip().lower()
    if encoding not in ("", "identity", "gzip", "deflate"):
        raise httpx.DecodingError("Unsupported content encoding")
    decoder = (
        zlib.decompressobj(31 if encoding == "gzip" else 15)
        if encoding in ("gzip", "deflate")
        else None
    )
    produced = 0
    try:
        for raw in chunks:
            pending = raw
            while pending:
                remaining = limit - produced
                if decoder is None:
                    output, pending = pending[:BLOCK], pending[BLOCK:]
                else:
                    output = decoder.decompress(pending, min(BLOCK, remaining + 1))
                    pending = decoder.unconsumed_tail
                if len(output) > remaining:
                    if remaining:
                        yield output[:remaining]
                    raise DecodedLimitError("Decoded response exceeds byte limit")
                produced += len(output)
                if output:
                    yield output
                if decoder is not None and decoder.unused_data:
                    raise httpx.DecodingError("Compressed stream has trailing or concatenated data")
        if decoder is not None and not decoder.eof:
            raise httpx.DecodingError("Compressed stream is incomplete")
    except zlib.error as error:
        raise httpx.DecodingError("Invalid compressed representation") from error


def response_chunks(response: httpx.Response, limit: int) -> Iterator[bytes]:
    """Read raw bytes, never HTTPX's automatic unbounded decompressor."""
    encoding = response.headers.get("content-encoding", "identity")
    if response.is_stream_consumed:
        # Mock/prebuffered responses cannot undo prior decompression allocations.
        if encoding.strip().lower() not in ("", "identity"):
            raise httpx.DecodingError("Encoded response was decoded before the bounded reader")
        chunks: Iterable[bytes] = (response.content,)
    else:
        chunks = response.iter_raw()
    yield from decode_chunks(chunks, encoding, limit)


def read_response(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_bytes: int,
    timeout: float = 20.0,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    json_body: object = None,
) -> bytes:
    """Current replacement for the frozen pilot's historical HTTP helper."""
    with client.stream(
        method,
        url,
        headers={**(headers or {}), "Accept-Encoding": "gzip, deflate, identity"},
        params=params,
        json=json_body,
        timeout=timeout,
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        return b"".join(response_chunks(response, max_bytes))
