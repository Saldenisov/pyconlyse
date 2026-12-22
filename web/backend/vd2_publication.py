"""Publish a VD2 artifact exactly once without overwriting an earlier result."""

from contextlib import contextmanager
import os
from pathlib import Path
from uuid import uuid4


def publish_new(staged: Path, destination: Path) -> None:
    """The caller owns cleanup of the staged file on the same volume."""
    if os.name == "nt":
        staged.rename(destination)
    else:
        os.link(staged, destination)


@contextmanager
def new_artifact(destination: Path):
    """Stage in the destination directory so Windows inherits the operator's access rights."""
    staged = destination.with_name(f".vd2-publish-{uuid4().hex}.tmp")
    # Acquire ownership before entering cleanup. A collision must leave the other writer alone.
    with staged.open("xb"):
        pass
    try:
        yield staged
        with staged.open("r+b") as stream:
            os.fsync(stream.fileno())
        publish_new(staged, destination)
    finally:
        staged.unlink(missing_ok=True)
