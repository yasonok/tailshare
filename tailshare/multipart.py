"""A very small multipart/form-data parser (no third-party dependency)."""
import re

_BOUNDARY_RE = re.compile(r'boundary="?([^";,]+)"?', re.IGNORECASE)
_DISPOSITION_NAME = re.compile(r'name="([^"]*)"', re.IGNORECASE)
_DISPOSITION_FILENAME = re.compile(r'filename="([^"]*)"', re.IGNORECASE)


class MultipartError(ValueError):
    """Raised when the body is not a multipart form we understand."""


def parse_multipart(body, content_type):
    """Split a multipart body into fields and files.

    Returns ``(fields, files)`` where ``fields`` maps a field name to text and
    ``files`` is a list of ``{"name", "filename", "data"}`` dicts.
    """
    match = _BOUNDARY_RE.search(content_type or "")
    if not match:
        raise MultipartError("missing multipart boundary")
    boundary = match.group(1).strip()
    delimiter = b"--" + boundary.encode("ascii")

    parts = body.split(delimiter)
    fields, files = {}, []
    for part in parts[1:]:
        if part[:2] == b"--":      # closing delimiter
            break
        part = part.lstrip(b"\r\n")
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        if data.endswith(b"\r\n"):
            data = data[:-2]
        headers = head.decode("utf-8", "replace")
        disposition = ""
        for line in headers.splitlines():
            if line.lower().startswith("content-disposition"):
                disposition = line
                break
        name_match = _DISPOSITION_NAME.search(disposition)
        if not name_match:
            continue
        name = name_match.group(1)
        file_match = _DISPOSITION_FILENAME.search(disposition)
        if file_match:
            files.append({"name": name, "filename": file_match.group(1), "data": data})
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files
