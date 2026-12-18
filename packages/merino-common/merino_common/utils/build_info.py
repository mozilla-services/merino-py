"""Report which build of an app is running, as an OpenTelemetry gauge."""

import logging
import pathlib
from collections.abc import Iterable

from opentelemetry.metrics import (
    CallbackOptions,
    MeterProvider,
    Observation,
    get_meter_provider,
)

from merino_common.utils.version import fetch_app_version_from_file

logger = logging.getLogger(__name__)


def register_build_info_gauge(
    meter_name: str,
    metric_name: str,
    *,
    meter_provider: MeterProvider | None = None,
    version_root: pathlib.Path | None = None,
) -> None:
    """Register an info gauge with the running build's `commit` from version.json as an
    attribute.

    Call this once per process, at startup. If version.json can't be read (in local
    development, for example), the error is logged and no gauge is registered, so the app
    still starts.

    Args:
        meter_name: Name of the meter that owns the gauge, e.g. "merino".
        metric_name: Name of the gauge, e.g. "merino.build_info".
        meter_provider: The MeterProvider to use. Defaults to the global one.
        version_root: The directory holding version.json. Defaults to the working directory.
    """
    try:
        version = fetch_app_version_from_file(version_root)
    except Exception:
        logger.warning("Not reporting %s: couldn't read version.json", metric_name, exc_info=True)
        return

    attributes = {"commit": version.commit}

    def observe(_options: CallbackOptions) -> Iterable[Observation]:
        return [Observation(1, attributes)]

    meter = (meter_provider or get_meter_provider()).get_meter(meter_name)
    meter.create_observable_gauge(
        name=metric_name,
        callbacks=[observe],
        unit="1",
        description="Always 1. The commit attribute identifies the running build.",
    )
