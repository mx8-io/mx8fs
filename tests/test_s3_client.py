"""Exercise the shared S3 client without sending requests to AWS."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from botocore.exceptions import ParamValidationError
from snapshot_restore_py import get_after_restore, get_before_snapshot

from mx8fs import file_io, lock, read_file_with_version
from mx8fs.file_io import s3_client


def _run_hook(registry: list[Any]) -> None:
    hooks = [entry for entry in registry if entry[0].__module__ == file_io.__name__]
    assert len(hooks) == 1
    hook, args, kwargs = hooks[0]
    hook(*args, **kwargs)


def _parallel_reads() -> None:
    start = Barrier(8)

    def read() -> object:
        start.wait(timeout=10)
        meta = s3_client.meta
        # An empty key reaches the real SDK's request validation without doing network I/O.
        with pytest.raises(ParamValidationError, match="Invalid length for parameter Key"):
            read_file_with_version("s3://bucket/")
        return meta

    with ThreadPoolExecutor(max_workers=start.parties) as pool:
        futures = [pool.submit(read) for _ in range(start.parties)]
        assert all(future.result() is s3_client.meta for future in futures)


def test_concurrent_first_use_reuses_one_client() -> None:
    _run_hook(get_before_snapshot())
    assert file_io._s3_client is None
    _parallel_reads()
    assert lock.s3_client.meta is s3_client.meta


@pytest.mark.parametrize("late_initialization", [False, True])
def test_restore_replaces_client_used_during_initialization(late_initialization: bool) -> None:
    _run_hook(get_before_snapshot())
    if late_initialization:
        # An earlier registered before-snapshot hook can still use S3 after ours.
        _parallel_reads()
    original = file_io._s3_client
    _run_hook(get_after_restore())
    restored = file_io._s3_client
    assert restored is not None
    assert restored is not original
    assert lock.s3_client.meta is restored.meta
    assert s3_client.meta is restored.meta
    assert vars(restored.meta.config)["max_pool_connections"] == vars(file_io.boto_config)["max_pool_connections"]
    _parallel_reads()
    assert s3_client.meta is restored.meta
