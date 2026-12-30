# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the bulk picture of the day upload command."""

import pytest
from pytest_mock import MockerFixture
from typer.testing import CliRunner

from merino.jobs.picture_of_the_day import cli


@pytest.mark.parametrize(
    ["failed_dates", "exit_code"],
    [([], 0), (["2027-01-14"], 1)],
    ids=["all-uploaded", "some-failed"],
)
def test_bulk_upload_exit_code(
    mocker: MockerFixture, failed_dates: list[str], exit_code: int
) -> None:
    """Exits non-zero and names the failed dates when any day failed to upload."""
    mocker.patch("merino.jobs.picture_of_the_day._bulk_potd_upload_job", return_value=failed_dates)

    result = CliRunner().invoke(cli, ["bulk-upload-wikimedia-potd"])

    assert result.exit_code == exit_code
    assert all(day in result.output for day in failed_dates)
