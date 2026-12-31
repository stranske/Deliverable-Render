"""Safe publication shared by local rendering commands."""

from __future__ import annotations

import errno
import os
import tempfile
from pathlib import Path


def publish(output: Path, content: bytes, inputs: tuple[Path, ...], *, force: bool = False) -> None:
    target = output.resolve()
    for item in inputs:
        resolved = item.resolve()
        if target == resolved:
            raise ValueError("output path aliases a rendering input")
        if not item.exists():
            continue
        try:
            if output.exists() and os.path.samefile(output, item):
                raise ValueError("output path aliases a rendering input")
        except FileNotFoundError:
            continue
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        if force:
            os.replace(name, output)
        else:
            try:
                os.link(name, output)
            except FileExistsError as exc:
                raise ValueError(
                    f"output already exists: {output} (pass --force to replace)"
                ) from exc
            except OSError as exc:
                if exc.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP}:
                    raise
                raise OSError(
                    exc.errno,
                    "destination does not support hard links; choose a compatible local folder. "
                    f"Original error: {exc.strerror}",
                    output,
                ) from exc
    finally:
        Path(name).unlink(missing_ok=True)
