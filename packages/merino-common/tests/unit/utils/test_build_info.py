# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the build_info.py utility module."""

import json
import logging
import pathlib

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from merino_common.testing.metrics import number_points
from merino_common.utils.build_info import register_build_info_gauge

METRIC_NAME = "test.build_info"


@pytest.fixture(name="reader")
def fixture_reader() -> InMemoryMetricReader:
    """Return a fresh in-memory metric reader."""
    return InMemoryMetricReader()


def test_reports_commit(tmp_path: pathlib.Path, reader: InMemoryMetricReader) -> None:
    """The gauge reports 1, with the commit from version.json as its only attribute."""
    (tmp_path / "version.json").write_text(
        json.dumps(
            {
                "source": "https://github.com/mozilla-services/merino-py",
                "version": "v1.2.3",
                "commit": "abc123",
                "build": "https://example.com/build/1",
            }
        )
    )

    register_build_info_gauge(
        "test",
        METRIC_NAME,
        meter_provider=MeterProvider(metric_readers=[reader]),
        version_root=tmp_path,
    )

    points = number_points(reader, METRIC_NAME)
    assert len(points) == 1
    assert points[0].value == 1
    assert dict(points[0].attributes or {}) == {"commit": "abc123"}


def test_missing_version_file_skips_gauge(
    tmp_path: pathlib.Path,
    reader: InMemoryMetricReader,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without version.json, a warning is logged and no gauge is registered."""
    with caplog.at_level(logging.WARNING):
        register_build_info_gauge(
            "test",
            METRIC_NAME,
            meter_provider=MeterProvider(metric_readers=[reader]),
            version_root=tmp_path,
        )

    assert number_points(reader, METRIC_NAME) == []
    assert any(METRIC_NAME in record.getMessage() for record in caplog.records)
