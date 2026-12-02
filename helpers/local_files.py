import typing


class OutFile(typing.NamedTuple):
    """A file that travels with an email: the attachments of a message being forwarded."""

    filename: str
    mime: str
    data: bytes
