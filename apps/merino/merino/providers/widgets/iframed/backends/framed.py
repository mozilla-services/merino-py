"""Framed Widgets backend."""

import aiodogstatsd
import asyncio
import hashlib
import json
import logging
import os
import re
import semver
import sentry_sdk
import tempfile

from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from pydantic import HttpUrl

from gcloud.aio.storage import Bucket, Storage

from merino.configs import settings
from merino.providers.widgets.iframed.backends.protocol import (
    FramedWidgetResponse,
    FramedWidgetGCS,
    PromotionStatus,
)
from merino.providers.widgets.iframed.backends.widgets_manifest import build_manifest
from merino.utils import task_runner

logger = logging.getLogger(__name__)

_gcs_file_cache_control = settings.widgets.providers.framed.gcs_file_cache_control
_delete_file_timeout = settings.widgets.providers.framed.delete_file_timeout
_delete_folder_timeout = settings.widgets.providers.framed.delete_folder_timeout
_download_file_timeout = settings.widgets.providers.framed.download_file_timeout
_download_release_timeout = settings.widgets.providers.framed.download_release_timeout
_fetch_widgets_timeout = settings.widgets.providers.framed.fetch_widgets_timeout
_rename_file_timeout = settings.widgets.providers.framed.rename_file_timeout
_rename_release_timeout = settings.widgets.providers.framed.rename_release_timeout
_upload_file_timeout = settings.widgets.providers.framed.upload_file_timeout
_upload_release_timeout = settings.widgets.providers.framed.upload_release_timeout
_wiz_client_id = settings.widgets.providers.framed.wiz_client_id
_wiz_client_secret = settings.widgets.providers.framed.wiz_client_secret
_wiz_scan_timeout = settings.widgets.providers.framed.wiz_scan_timeout

_ASYNC_TASK_NAME_PREFIX = "widgets.framed."
_ASYNC_TASK_NAME_SUFFIX = "#"


class FramedWidgetsBackend:
    """Backend for fetching the latest release URLs for all framed widgets."""

    gcs_client: Storage
    cached_widgets: dict[str, FramedWidgetResponse]
    metrics_client: aiodogstatsd.Client
    widgets_manifest: list[FramedWidgetGCS]

    def __init__(
        self,
        gcs_client: Storage,
        metrics_client: aiodogstatsd.Client,
    ) -> None:
        """Initialize the backend."""
        self.gcs_client = gcs_client
        # store results of the previous fetch as a backup cache should the next fetch fail for any particular widgets
        self.cached_widgets = {}
        self.metrics_client = metrics_client
        self.widgets_manifest = build_manifest()

    async def fetch(self) -> list[FramedWidgetResponse]:
        """Fetch framed widget data from GCS."""
        response: list[FramedWidgetResponse] = []

        # batch up fetching latest widgets
        wrapped_tasks = [
            asyncio.create_task(
                self._build_widget_response(widget),
                name=f"{_ASYNC_TASK_NAME_PREFIX}{widget.id}",
            )
            for widget in self.widgets_manifest
        ]

        # wait for all widget fetches to complete
        await task_runner.gather(
            wrapped_tasks,
            timeout=_fetch_widgets_timeout,
            timeout_cb=self.build_widget_response_metrics_timeout_handler,
        )

        # merge widgets manifest and wrapped tasks as tuples.
        # as wrapped_tasks is built from widgets_manifest, they are essentially pre/post
        # representations of the data.
        for widget, task in zip(self.widgets_manifest, wrapped_tasks):
            # if the async task completed (and wasn't cancelled due to timeout), store the task result. otherwise (if the task isn't done or was cancelled), the result is None.
            fresh_widget = task.result() if task.done() and not task.cancelled() else None

            # determine if we should return the fresh widget (if exists) or the cached version (also if exists).
            # if neither exist, the widget is omitted from the response.
            if fresh_widget is not None:
                # if the fresh_widget exists, store it in the cache and add it to the response
                self.cached_widgets[widget.id] = fresh_widget

                response.append(fresh_widget)
            elif (cached_widget := self.cached_widgets.get(widget.id)) is not None:
                # otherwise, if the widget has a cached version, log a warning and add the cached widget to the response
                logger.warning(
                    "Framed widget fetch failed, returning cached version",
                    extra={"id": widget.id, "url": str(cached_widget.url)},
                )

                # keep a tally of how often a cached widget is served
                self.metrics_client.increment(
                    "providers.widgets.framed.stale", tags={"widget": widget.id}
                )

                response.append(cached_widget)

        return response

    def build_widget_response_metrics_timeout_handler(self, tasks: list[asyncio.Task]) -> None:
        """Timeout handler to record metrics for timed out request to get API response for a widget."""
        for task in tasks:
            widget_id = task.get_name().removeprefix(_ASYNC_TASK_NAME_PREFIX)

            self.metrics_client.increment(
                "providers.widgets.framed.query.timeout", tags={"widget": widget_id}
            )

    def download_file_metrics_timeout_handler(self, tasks: list[asyncio.Task]) -> None:
        """Timeout handler to record metrics for timed out file download."""
        for task in tasks:
            widget_id = (
                task.get_name()
                .removeprefix(_ASYNC_TASK_NAME_PREFIX)
                .split(_ASYNC_TASK_NAME_SUFFIX, 1)[0]
            )

            self.metrics_client.increment(
                "providers.widgets.framed.download.timeout", tags={"widget": widget_id}
            )

    def upload_file_metrics_timeout_handler(self, tasks: list[asyncio.Task]) -> None:
        """Timeout handler to record metrics for timed out file upload."""
        for task in tasks:
            widget_id = (
                task.get_name()
                .removeprefix(_ASYNC_TASK_NAME_PREFIX)
                .split(_ASYNC_TASK_NAME_SUFFIX, 1)[0]
            )

            self.metrics_client.increment(
                "providers.widgets.framed.upload.timeout", tags={"widget": widget_id}
            )

    def rename_file_metrics_timeout_handler(self, tasks: list[asyncio.Task]) -> None:
        """Timeout handler to record metrics for timed out file rename."""
        for task in tasks:
            widget_id = (
                task.get_name()
                .removeprefix(_ASYNC_TASK_NAME_PREFIX)
                .split(_ASYNC_TASK_NAME_SUFFIX, 1)[0]
            )

            self.metrics_client.increment(
                "providers.widgets.framed.rename.timeout", tags={"widget": widget_id}
            )

    async def _build_widget_response(self, widget: FramedWidgetGCS) -> FramedWidgetResponse | None:
        """Retrieve the latest semver for the given framed widget and returns a FramedWidgetResponse, or None in the case of error."""
        try:
            latest_semver = await self._get_latest_semver_from_gcs(widget.bucket_name)

            # build the public URL
            url = FramedWidgetsBackend.build_public_url(widget.cdn_host, latest_semver)

            return FramedWidgetResponse(
                enabled=widget.enabled, id=widget.id, vendor=widget.vendor, url=url
            )
        except Exception as e:
            logger.warning(
                "Error retrieving latest semver for framed widget",
                extra={"id": widget.id, "bucket": widget.bucket_name, "error": str(e)},
            )
            return None

    async def _get_latest_semver_from_gcs(self, bucket_name: str) -> str:
        """Return latest semver release from the given GCS bucket_name."""
        gcs_folders = await self._get_bucket_folders(bucket_name=bucket_name)

        highest_semver = FramedWidgetsBackend.get_highest_semver(gcs_folders)

        # if no semver folder was found, raise (handled by calling function)
        if highest_semver is None:
            raise ValueError("No release folders found.")

        return highest_semver

    async def _get_bucket_folders(self, bucket_name: str) -> set[str]:
        """Retrieve all folders (blobs with a trailing "/") in the given GCS bucket."""
        bucket = Bucket(storage=self.gcs_client, name=bucket_name)
        blobs = await bucket.list_blobs(delimiter="/")

        # list_blobs returns all the files "left" of the given delimiter, even if
        # they don't end with the delimiter - keeping the list restricted to only
        # "root" files and "folders" (GCS doesn't really have folders) as we don't
        # want to return any files within folders. that being said, as we only
        # want folders here, we filter out the result set to items ending with "/".
        #
        # and one more "blob" for good measure.
        return {blob for blob in blobs if blob.endswith("/")}

    async def promote_widgets(self) -> dict[str, PromotionStatus]:
        """Promote the widget from the quarantine bucket to public bucket on success.

        Returns a dict with promotion status for each widget that has a quarantine bucket, e.g.
        {
         "horoscopes": "promoted",
         "solitaire": "skipped",
         "travel": "error",
        }
        """
        results: dict[str, PromotionStatus] = {}

        # widgets are processed one at a time.
        for widget in self.widgets_manifest:
            # in case we have WIP widgets without a quarantine bucket
            if not widget.quarantine_bucket_name:
                continue

            release: str | None = None

            # try to get the latest release from the widget's quarantine
            # bucket. note - a quarantine bucket, when first set up, may be empty,
            # which will raise a ValueError.
            try:
                release = await self._get_latest_semver_from_gcs(
                    bucket_name=widget.quarantine_bucket_name
                )
            except ValueError:
                # just log that the quarantine bucket had no release. we don't
                # need to send an error to sentry. also, move to the next iteration
                # of the loop.
                logger.info(
                    "Quarantine bucket has no releases",
                    extra={
                        "id": widget.id,
                        "bucket": widget.quarantine_bucket_name,
                    },
                )

                results[widget.id] = "skipped"

                continue
            except Exception as ex:
                # capture a GCS failure and treat as an error result, move to the next
                # iteration of the loop.
                logger.info(
                    "Error promoting framed widget release",
                    extra={
                        "id": widget.id,
                        "bucket": widget.quarantine_bucket_name,
                        "error": str(ex),
                    },
                )

                sentry_sdk.capture_exception(ex)

                results[widget.id] = "error"

                continue

            try:
                results[widget.id] = await self._process_release(widget, release)
            except Exception as ex:
                # cover any issue encountered while processing the release.
                # if one widget fails, the remaining widgets will still be attempted to be processed.
                logger.info(
                    "Error promoting framed widget release",
                    extra={
                        "id": widget.id,
                        "bucket": widget.quarantine_bucket_name,
                        "release": release,
                        "error": str(ex),
                    },
                )

                sentry_sdk.capture_exception(ex)

                results[widget.id] = "error"

        logger.info("Framed widget promotion results", extra={"results": results})

        return results

    async def _process_release(self, widget: FramedWidgetGCS, release: str) -> PromotionStatus:
        """Attempt to promote a semver release from a quarantine bucket to a public-facing bucket."""
        sha256sums_file = f"{release}/SHA256SUMS"

        # first check - make sure the release is not yet in the public facing bucket
        public_files = await self._get_release_files_from_bucket(
            release=release, bucket_name=widget.bucket_name
        )

        quarantine_files = await self._get_release_files_from_bucket(
            release=release, bucket_name=widget.quarantine_bucket_name
        )

        # if the whole release is already in the public-facing bucket, skip.
        if FramedWidgetsBackend._release_already_promoted(
            public_files=public_files,
            quarantine_files=quarantine_files,
            sha256sums_file=sha256sums_file,
        ):
            logger.info(
                "Widget promotion skipped - already promoted",
                extra={"widget_id": widget.id, "release": release},
            )
            return "skipped"

        # if SHA256SUMS is missing, exit early. should be a rare edge case, but good to check.
        if sha256sums_file not in quarantine_files:
            FramedWidgetsBackend._report_release_failure(
                widget.id, release, "missing SHA256SUMS file", context={"files": quarantine_files}
            )
            return "error"

        try:
            sha256sums = await self._get_sha256sums(
                semver=release, bucket_name=widget.quarantine_bucket_name
            )
        except Exception as ex:
            # covers both download failures and a malformed SHA256SUMS file.
            FramedWidgetsBackend._report_release_failure(
                widget.id, release, "SHA256SUMS could not be read", exception=ex
            )
            return "error"

        if not FramedWidgetsBackend.verify_release_completeness(
            sha256sums, quarantine_files, release
        ):
            FramedWidgetsBackend._report_release_failure(
                widget.id,
                release,
                "files in GCS don't match SHA256SUMS",
                context={"files": quarantine_files},
            )
            return "error"

        # SHA256SUMS was already downloaded and parsed above. it isn't listed in itself, and does
        # not need to be uploaded to the public-facing bucket, so it isn't downloaded again.
        quarantine_files.remove(sha256sums_file)

        # download the release to a temp dir and check all files.
        # this "with" context will delete all files in tmpdir_name once the context ends, so we don't have to do any additional cleanup.
        with tempfile.TemporaryDirectory() as tmpdir_name:
            local_files = await self._download_release_files(
                widget, release, quarantine_files, tmpdir_name
            )

            if local_files is None:
                FramedWidgetsBackend._report_release_failure(
                    widget.id, release, "release files failed to download"
                )
                return "error"

            release_dir = os.path.join(tmpdir_name, release)

            # verify_release_checksums logs and reports any failure to Sentry.
            if not FramedWidgetsBackend.verify_release_checksums(
                sha256sums, local_files, release_dir, widget.id, release
            ):
                return "error"

            # scan the downloaded release with Wiz. wiz_scan logs and reports any failure to Sentry.
            if not await self.wiz_scan(
                local_directory=release_dir, widget_id=widget.id, release=release
            ):
                return "error"

            # excellent! the release passes all the tests - now time to upload it to the public facing bucket (but into a "hidden" folder first)

            # create a 'hidden' folder name
            hidden_folder = FramedWidgetsBackend._create_hidden_folder_name()

            remote_files = await self._upload_release_to_hidden_folder(
                widget_id=widget.id,
                local_files=local_files,
                release=release,
                hidden_folder=hidden_folder,
                bucket_name=widget.bucket_name,
            )

            # if the upload failed, the status is error.
            # _upload_release_to_hidden_folder handles Sentry calls.
            if remote_files is None:
                return "error"

            # the release is now in a "hidden" folder in the public facing bucket - next step
            # is to copy that release to the proper semver-named folder. this step also cleans up (deletes) the hidden folder.

            release_promoted = await self._promote_hidden_release_to_semver(
                widget_id=widget.id,
                hidden_folder=hidden_folder,
                remote_files=remote_files,
                release=release,
                bucket_name=widget.bucket_name,
            )

            # if the release promotion failed, the status is "error".
            # again, _promote_hidden_release_to_semver handles Sentry calls.
            if not release_promoted:
                return "error"

            # if all the above succeeded, we have a promoted release. good job by everyone.
            logger.info(
                "Widget release promoted!",
                extra={"widget_id": widget.id, "release": release, "bucket": widget.bucket_name},
            )
            return "promoted"

    async def _download_release_files(
        self, widget: FramedWidgetGCS, release: str, files: list[str], tmp_dir: str
    ) -> list[str] | None:
        """Download all release files to tmp_dir. Return local paths, or None if any download failed."""
        wrapped_tasks = [
            asyncio.create_task(
                self._download_blob(
                    bucket_name=widget.quarantine_bucket_name, blob_name=file, tmp_dir=tmp_dir
                ),
                name=f"{_ASYNC_TASK_NAME_PREFIX}{widget.id}{_ASYNC_TASK_NAME_SUFFIX}{file}",
            )
            for file in files
        ]

        await task_runner.gather(
            wrapped_tasks,
            timeout=_download_release_timeout,
            timeout_cb=self.download_file_metrics_timeout_handler,
        )

        local_files: list[str] = []

        # each file has a sibling task, so we can group these into tuples
        for file, task in zip(files, wrapped_tasks):
            if not task.done() or task.cancelled() or task.exception() is not None:
                # if any file in the list fails to download, the process as a whole should exit, so we return None.
                # the caller reports the failure to Sentry, so this only logs which file failed.
                logger.info(
                    "Framed widget release file failed to download",
                    extra={
                        "id": widget.id,
                        "release": release,
                        "file": file,
                        "error": str(task.exception())
                        if task.done() and not task.cancelled()
                        else "timed out",
                    },
                )
                return None

            # task.result() is the return value of _download_blob - so, a local file path
            local_files.append(task.result())

        return local_files

    async def _download_blob(self, bucket_name: str, blob_name: str, tmp_dir: str) -> str:
        """Download a blob from GCS. Used for SHA verification and uploading the file to the public facing bucket."""
        # make sure the destination directory exists.
        # GCS file names contain the full path, e.g. "1.2.0/images/foo.png" - the below makes sure that "1.2.0" and "images" folders exist on the local file system.
        local_path = os.path.join(tmp_dir, blob_name)

        if not Path(local_path).resolve().is_relative_to(Path(tmp_dir).resolve()):
            raise ValueError(f"Invalid local path for blob_name {blob_name}.")

        os.makedirs(os.path.dirname(local_path), exist_ok=True)

        await self.gcs_client.download_to_filename(
            bucket=bucket_name,
            object_name=blob_name,
            filename=local_path,
            timeout=_download_file_timeout,
        )

        return local_path

    async def _get_release_files_from_bucket(self, release: str, bucket_name: str) -> list[str]:
        """Get all files in the given semver folder. Used to see if a release was already promoted (public-facing bucket) and to get all files from quarantine bucket for verification."""
        bucket = Bucket(storage=self.gcs_client, name=bucket_name)

        # get all blobs matching the given release's semver prefix
        # the prefix must end with a slash so we don't get false positives
        blobs = await bucket.list_blobs(prefix=f"{release}/")

        # make sure we don't return any "empty" directories
        return [blob for blob in blobs if not blob.endswith("/")]

    async def _get_sha256sums(self, semver: str, bucket_name: str) -> list[tuple[str, str]]:
        """Download the SHA256SUMS file for the given release and parse it."""
        # the SHA256SUMS file will always be at the root of the release
        data: bytes = await self.gcs_client.download(bucket_name, f"{semver}/SHA256SUMS")
        return FramedWidgetsBackend.parse_sha256sums(data.decode("utf-8"))

    async def wiz_scan(self, local_directory: str, widget_id: str, release: str) -> bool:
        """Scan the given local directory with Wiz and return True (success) or False (failure).

        Any failure - missing credentials, the CLI failing to run or timing out, unparseable
        output, or a scan that doesn't pass all checks - is logged and sent to Sentry.
        """
        if not _wiz_client_id or not _wiz_client_secret:
            FramedWidgetsBackend._report_wiz_failure(
                widget_id, release, "Wiz credentials are not configured"
            )
            return False

        args = FramedWidgetsBackend.build_wiz_args(
            local_directory=local_directory, widget_id=widget_id, release=release
        )

        # add wiz creds to the environment for the subprocess call
        env = {
            **os.environ,
            "WIZ_CLIENT_ID": _wiz_client_id,
            "WIZ_CLIENT_SECRET": _wiz_client_secret,
        }

        try:
            process = await asyncio.create_subprocess_exec(
                *args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except OSError as ex:
            # e.g. the Wiz CLI isn't installed at the expected path
            FramedWidgetsBackend._report_wiz_failure(
                widget_id, release, "Wiz CLI failed to start", exception=ex
            )
            return False

        try:
            output, error = await asyncio.wait_for(
                process.communicate(), timeout=_wiz_scan_timeout
            )
        except TimeoutError:
            # make sure a hung scan doesn't outlive this iteration
            process.kill()
            await process.wait()
            FramedWidgetsBackend._report_wiz_failure(widget_id, release, "Wiz scan timed out")
            return False

        try:
            wiz_json = json.loads(output)
        except ValueError:
            # stderr is the most useful debugging info when there's no JSON to parse
            FramedWidgetsBackend._report_wiz_failure(
                widget_id,
                release,
                "Wiz scan output was not valid JSON",
                context={
                    "returncode": process.returncode,
                    "stderr": error.decode("utf-8", errors="replace")[-1000:],
                },
            )
            return False

        if not FramedWidgetsBackend.check_wiz_scan(wiz_json):
            FramedWidgetsBackend._report_wiz_failure(
                widget_id,
                release,
                "Wiz scan did not pass",
                context=FramedWidgetsBackend.summarize_wiz_scan(wiz_json),
            )
            return False

        logger.info(f"{widget_id} release {release} passed Wiz scan.")
        return True

    async def _upload_release_to_hidden_folder(
        self,
        widget_id: str,
        local_files: list[str],
        release: str,
        hidden_folder: str,
        bucket_name: str,
    ) -> list[str] | None:
        """Upload a verified release to a 'hidden' folder in a public-facing bucket. Any failed file upload fails
        the process and sends a single Sentry error. Returns a list of uploaded file names on success, None on failure.
        """
        # build the tuple of files to upload - (local file path, destination file name)
        files_to_upload = FramedWidgetsBackend._build_file_upload_list(
            local_files=local_files, release=release, hidden_folder=hidden_folder
        )

        # if we couldn't create the list, exit
        if files_to_upload is None:
            sentry_sdk.capture_message(
                "Failed to create a list of files to upload",
                level="error",
                scope=lambda scope: scope.set_context(
                    "file upload list failure",
                    {"widget_id": widget_id, "release": release, "hidden_folder": hidden_folder},
                ),
            )

            return None

        # if we couldn't upload all release files, exit
        if not await self._upload_release_files(
            widget_id=widget_id,
            release=release,
            files_to_upload=files_to_upload,
            bucket_name=bucket_name,
        ):
            sentry_sdk.capture_message(
                "Failed to upload the widget release",
                level="error",
                scope=lambda scope: scope.set_context(
                    "release upload failure",
                    {"widget_id": widget_id, "release": release, "hidden_folder": hidden_folder},
                ),
            )

            if not await self._delete_remote_folder(
                widget_id=widget_id, folder=hidden_folder, bucket_name=bucket_name
            ):
                sentry_sdk.capture_message(
                    "Failed to delete partial widget upload",
                    level="error",
                    scope=lambda scope: scope.set_context(
                        "release upload failure",
                        {
                            "widget_id": widget_id,
                            "release": release,
                            "hidden_folder": hidden_folder,
                        },
                    ),
                )

            return None

        # return the list of uploaded files to be renamed
        return [upload_file_name for _, upload_file_name in files_to_upload]

    async def _upload_release_files(
        self,
        widget_id: str,
        release: str,
        files_to_upload: list[tuple[str, str]],
        bucket_name: str,
    ) -> bool:
        """Upload all release files to a public-facing bucket."""
        wrapped_tasks = [
            asyncio.create_task(
                self._upload_release_file(
                    local_file_path=local_file_path,
                    upload_file_name=upload_file_name,
                    bucket_name=bucket_name,
                ),
                name=f"{_ASYNC_TASK_NAME_PREFIX}{widget_id}{_ASYNC_TASK_NAME_SUFFIX}{local_file_path}",
            )
            for local_file_path, upload_file_name in files_to_upload
        ]

        await task_runner.gather(
            wrapped_tasks,
            timeout=_upload_release_timeout,
            timeout_cb=self.upload_file_metrics_timeout_handler,
        )

        # each file has a sibling task, so we can group these into tuples
        for file_paths, task in zip(files_to_upload, wrapped_tasks):
            if not task.done() or task.cancelled() or task.exception() is not None:
                # if any file in the list fails to upload, the process as a whole should exit, so we return False
                logger.warning(
                    "Framed widget release file failed to upload",
                    extra={
                        "widget_id": widget_id,
                        "release": release,
                        "file": file_paths[0],
                        "exception": str(task.exception())
                        if task.done() and not task.cancelled()
                        else None,
                    },
                )

                return False

            # task.result() is the result of _upload_release_file - True or False
            # if False, the entire upload fails - exit early
            if not task.result():
                return False

        return True

    async def _upload_release_file(
        self, local_file_path: str, upload_file_name: str, bucket_name: str
    ) -> bool:
        """Upload a file to GCS."""
        try:
            await self.gcs_client.upload_from_filename(
                bucket=bucket_name,
                object_name=upload_file_name,
                filename=local_file_path,
                timeout=_upload_file_timeout,
                # note - metadata is persisted on copy (which is performed for
                # final "promotion"), so we only need to set this during the
                # initial upload.
                metadata={"Cache-Control": _gcs_file_cache_control},
            )
        except Exception as e:
            logger.warning(
                "Failed to upload framed widget file",
                extra={
                    "local_file_path": local_file_path,
                    "upload_file_name": upload_file_name,
                    "bucket": bucket_name,
                    "error": str(e),
                },
            )

            return False

        return True

    async def _promote_hidden_release_to_semver(
        self,
        widget_id: str,
        hidden_folder: str,
        remote_files: list[str],
        release: str,
        bucket_name: str,
    ) -> bool:
        """Rename an uploaded release from a 'hidden' folder to a semver folder so it's picked up by the API response. Any failed file rename fails
        the process and sends a Sentry error. Returns True on success, False on failure.
        """
        # build the tuple of files to rename - (remote file path, destination file name)
        files_to_rename = FramedWidgetsBackend._build_file_rename_list(
            remote_files=remote_files, release=release, hidden_folder=hidden_folder
        )

        # if we couldn't create the list, exit
        if files_to_rename is None:
            sentry_sdk.capture_message(
                "Failed to create a list of files to rename",
                level="error",
                scope=lambda scope: scope.set_context(
                    "file rename list failure",
                    {"widget_id": widget_id, "release": release, "hidden_folder": hidden_folder},
                ),
            )

            return False

        # try to rename all the files
        rename_success = await self._rename_release_files(
            widget_id=widget_id,
            release=release,
            files_to_rename=files_to_rename,
            bucket_name=bucket_name,
        )

        # if the rename failed, log to sentry and delete the partial release folder
        if not rename_success:
            sentry_sdk.capture_message(
                "Failed to rename the widget release",
                level="error",
                scope=lambda scope: scope.set_context(
                    "rename release failure",
                    {"widget_id": widget_id, "release": release, "hidden_folder": hidden_folder},
                ),
            )

            # if the rename failed, delete all files that may have been successfully renamed
            if not await self._delete_remote_folder(
                widget_id=widget_id, folder=release, bucket_name=bucket_name
            ):
                sentry_sdk.capture_message(
                    "Failed to delete the partial widget release folder",
                    level="error",
                    scope=lambda scope: scope.set_context(
                        "delete folder failure",
                        {"widget_id": widget_id, "release": release},
                    ),
                )

        # also attempt to delete the related hidden folder, as it now serves no purpose.
        # we don't need to alert on this - if it remains in the bucket it causes no harm.
        await self._delete_remote_folder(
            widget_id=widget_id, folder=hidden_folder, bucket_name=bucket_name
        )

        return rename_success

    async def _rename_release_files(
        self,
        widget_id: str,
        release: str,
        files_to_rename: list[tuple[str, str]],
        bucket_name: str,
    ) -> bool:
        """Promote a release uploaded to a hidden folder by renaming files to match the actual release."""
        wrapped_tasks = [
            asyncio.create_task(
                self._rename_release_file(
                    original_file_name=original_file_name,
                    new_file_name=new_file_name,
                    bucket_name=bucket_name,
                ),
                name=f"{_ASYNC_TASK_NAME_PREFIX}{widget_id}{_ASYNC_TASK_NAME_SUFFIX}{new_file_name}",
            )
            for original_file_name, new_file_name in files_to_rename
        ]

        await task_runner.gather(
            wrapped_tasks,
            timeout=_rename_release_timeout,
            timeout_cb=self.rename_file_metrics_timeout_handler,
        )

        # each file has a sibling task, so we can group these into tuples
        for file_paths, task in zip(files_to_rename, wrapped_tasks):
            if not task.done() or task.cancelled() or task.exception() is not None:
                # if any file in the list fails to rename, the process as a whole should exit, so we return False
                logger.warning(
                    "Framed widget release file failed to be renamed",
                    extra={
                        "widget_id": widget_id,
                        "release": release,
                        "file": file_paths[0],
                        "exception": str(task.exception())
                        if task.done() and not task.cancelled()
                        else None,
                    },
                )

                return False

            # task.result() is the result of _rename_release_file - True or False
            # if False, the entire rename fails - exit early
            if not task.result():
                return False

        return True

    async def _rename_release_file(
        self, original_file_name: str, new_file_name: str, bucket_name: str
    ) -> bool:
        """Rename a file in GCS."""
        try:
            # unfortunately, the gcs_client library doesn't support GCS' native `move` function,
            # so we need to copy - not the worst (but requires a later 'delete' process).
            # note - we do not need to re-state cache-control here. the value set during initial
            # upload will persist.
            await self.gcs_client.copy(
                bucket=bucket_name,
                object_name=original_file_name,
                destination_bucket=bucket_name,
                new_name=new_file_name,
                timeout=_rename_file_timeout,
            )
        except Exception as e:
            logger.warning(
                "Failed to rename framed widget file",
                extra={
                    "original_file_name": original_file_name,
                    "new_file_name": new_file_name,
                    "bucket": bucket_name,
                    "error": str(e),
                },
            )

            return False

        return True

    async def _delete_remote_folder(self, widget_id: str, folder: str, bucket_name: str) -> bool:
        """Delete every file in a GCS folder. Returns True on success, False on failure. Used to clean up failed upload and/or rename."""
        try:
            file_names = await self._get_release_files_from_bucket(
                release=folder, bucket_name=bucket_name
            )
        except Exception as e:
            logger.warning(
                "Failed to list files when trying to delete a remote folder",
                extra={"widget_id": widget_id, "folder": folder, "error": str(e)},
            )
            return False

        wrapped_tasks = [
            asyncio.create_task(
                self._delete_file(file_name=file_name, bucket_name=bucket_name),
                name=f"{_ASYNC_TASK_NAME_PREFIX}{widget_id}{_ASYNC_TASK_NAME_SUFFIX}{file_name}",
            )
            for file_name in file_names
        ]

        await task_runner.gather(wrapped_tasks, timeout=_delete_folder_timeout)

        return all(
            task.done() and not task.cancelled() and task.exception() is None and task.result()
            for task in wrapped_tasks
        )

    async def _delete_file(self, file_name: str, bucket_name: str) -> bool:
        """Delete a single file from GCS. Returns True on success, False on failure."""
        try:
            await self.gcs_client.delete(
                bucket=bucket_name, object_name=file_name, timeout=_delete_file_timeout
            )
        except Exception as e:
            logger.warning(
                "Failed to delete framed widget file",
                extra={"file_name": file_name, "bucket": bucket_name, "error": str(e)},
            )

            return False

        return True

    @staticmethod
    def _release_already_promoted(
        public_files: list[str], quarantine_files: list[str], sha256sums_file: str
    ) -> bool:
        """Determine if the quarantine release already exists in the public-facing bucket."""
        # for a release to be considered already promoted, it should have all the quarantine
        # files, minus the SHA256SUMs file.
        expected_public_files = set(quarantine_files) - {sha256sums_file}

        return bool(public_files and set(public_files) == expected_public_files)

    @staticmethod
    def _build_file_rename_list(
        remote_files: list[str], release: str, hidden_folder: str
    ) -> list[tuple[str, str]] | None:
        """Build a tuple of files to rename - (remote file path, destination file path). Returns None on failure."""
        files_to_rename: list[tuple[str, str]] = []

        # build a list of tuples (remote file path, destination path)
        for remote_file_path in remote_files:
            # replace the hidden_folder text with the release text, e.g. "_pre_release2026" > "1.2.0"
            destination_file_path = remote_file_path.replace(hidden_folder, release, count=1)

            # if for some reason the text replacement fails, return None
            if destination_file_path == remote_file_path:
                return None

            files_to_rename.append((remote_file_path, destination_file_path))

        return files_to_rename if len(files_to_rename) else None

    @staticmethod
    def _build_file_upload_list(
        local_files: list[str], release: str, hidden_folder: str
    ) -> list[tuple[str, str]] | None:
        """Build a tuple of files to upload - (local file path, destination file path). Returns None on failure."""
        files_to_upload: list[tuple[str, str]] = []

        # build a list of tuples (local file path, destination upload name)
        for local_file_path in local_files:
            # get the upload file name (including "path" - which, in GCS, is just a part of the name)
            upload_file_name = FramedWidgetsBackend._prepare_upload_file_name(
                local_file_path=local_file_path, release=release, hidden_folder=hidden_folder
            )

            # if an upload file name couldn't be generated, treat the entire upload as a failure
            if upload_file_name is None:
                return None

            files_to_upload.append((local_file_path, upload_file_name))

        return files_to_upload if len(files_to_upload) else None

    @staticmethod
    def _prepare_upload_file_name(
        local_file_path: str, release: str, hidden_folder: str
    ) -> str | None:
        """Create a GCS file name from a local file path, to be placed in a 'hidden' folder. Returns the intended GCS filename on success or None on failure."""
        # get just the file name, without the local file path prefix or the release prefix
        file_path_parts = local_file_path.split(f"/{release}/", maxsplit=1)

        # sanity check - was the release actually in the local file path?
        # and was a hidden folder value actually passed in?
        if len(file_path_parts) != 2 or not hidden_folder:
            logger.warning(
                "Failed to create an upload file name for Widget release - invalid file_path/release combination",
                extra={
                    "file_path": local_file_path,
                    "release": release,
                    "hidden_folder": hidden_folder,
                },
            )

            return None

        return f"{hidden_folder}/{file_path_parts[1]}"

    @staticmethod
    def _create_hidden_folder_name() -> str:
        """Create a 'hidden' (e.g. non-semver) folder name for uploading to GCS."""
        return f"_pre_release_{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"

    @staticmethod
    def _report_release_failure(
        widget_id: str,
        release: str,
        reason: str,
        context: dict[str, Any] | None = None,
        exception: Exception | None = None,
    ) -> None:
        """Log a release that failed verification and send a single event for it to Sentry.

        Logs at info level, as an error-level log would send a second Sentry event.
        """
        details = {"id": widget_id, "release": release, "reason": reason, **(context or {})}

        logger.info("Framed widget release failed verification", extra=details)

        if exception is not None:
            sentry_sdk.capture_exception(exception)
        else:
            sentry_sdk.capture_message(
                f"{widget_id} release {release} failed verification: {reason}",
                level="error",
                scope=lambda scope: scope.set_context("release verification failure", details),
            )

    @staticmethod
    def _report_wiz_failure(
        widget_id: str,
        release: str,
        reason: str,
        context: dict[str, Any] | None = None,
        exception: Exception | None = None,
    ) -> None:
        """Log a failed Wiz scan and send it to Sentry."""
        details = {"id": widget_id, "release": release, "reason": reason, **(context or {})}

        logger.info("Framed widget release failed Wiz scan", extra=details)

        if exception is not None:
            sentry_sdk.capture_exception(exception)
        else:
            sentry_sdk.capture_message(
                f"{widget_id} release {release} failed Wiz scan: {reason}",
                level="error",
                scope=lambda scope: scope.set_context("wiz scan failure", details),
            )

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        """Return value if it's a dict, otherwise an empty dict."""
        return value if isinstance(value, dict) else {}

    @staticmethod
    def summarize_wiz_scan(wiz_json: Any) -> dict[str, Any]:
        """Pull the fields checked by check_wiz_scan out of the Wiz output, for logging/Sentry.

        The full output can be large, so only the relevant fields are kept. Missing fields map
        to None.
        """
        # json.loads can return any JSON value (object, array, string, number, null), at the top
        # level and in every section. Treat anything that isn't an object as empty, so a missing
        # or malformed section maps to None (and fails check_wiz_scan) rather than raising.
        as_dict = FramedWidgetsBackend._as_dict

        wiz_json = as_dict(wiz_json)
        status = as_dict(wiz_json.get("status"))
        analytics = as_dict(as_dict(wiz_json.get("result")).get("analytics"))
        malware = as_dict(analytics.get("malware"))

        return {
            "state": status.get("state"),
            "verdict": status.get("verdict"),
            "malware_count": malware.get("totalCount"),
            "files_scanned_count": analytics.get("filesScannedCount"),
        }

    @staticmethod
    def build_wiz_args(local_directory: str, widget_id: str, release: str) -> list[str]:
        """Build the Wiz CLI arguments."""
        return [
            # this is where Wiz CLI is downloaded in the Docker image.
            "/usr/local/bin/wizcli",
            "scan",
            "dir",
            local_directory,
            # we need this to parse the output
            "--stdout=json",
            "--no-color",
            "--no-style",
            # helps identify scans in the Wiz dashboard
            f"--name={widget_id}-{release}",
        ]

    @staticmethod
    def check_wiz_scan(wiz_json: Any) -> bool:
        """Perform necessary checks on the results of the Wiz scan.

        Returns False if any check fails, or if the output is missing an expected field.
        """
        # parse result_json for the following:
        # see https://mozilla-hub.atlassian.net/browse/HNT-4231?focusedCommentId=1971512
        # - status.state == "SUCCESS"
        # - status.verdict == "PASSED_BY_POLICY"
        # - result.analytics.malware.totalCount == 0
        # - result.analytics.filesScannedCount > 0
        summary = FramedWidgetsBackend.summarize_wiz_scan(wiz_json)
        malware_count = summary["malware_count"]
        files_scanned_count = summary["files_scanned_count"]

        return (
            summary["state"] == "SUCCESS"
            and summary["verdict"] == "PASSED_BY_POLICY"
            # make sure the counts are numbers, so a missing field can never pass.
            and isinstance(malware_count, int)
            and malware_count == 0
            and isinstance(files_scanned_count, int)
            and files_scanned_count > 0
        )

    @staticmethod
    def get_highest_semver(releases: set[str]) -> str | None:
        """Filter a set of strings to only those matching a semver naming convention and return the highest version."""
        # filter out any non-valid semver names, and remove any trailing slashes
        # (slashes are included in the GCS response)
        semver_strings = [r.strip("/") for r in releases if semver.Version.is_valid(r.strip("/"))]

        if len(semver_strings) == 0:
            return None

        # convert strings to Version objects for comparison below
        all_semvers = [semver.Version.parse(ss) for ss in semver_strings]

        # filter out any pre-release or build versions just in case
        semvers = [s for s in all_semvers if s.prerelease is None and s.build is None]

        # if we only found pre-release and build versions, there are no valid versions for this widget
        if len(semvers) == 0:
            return None

        # return the highest version as a string
        return str(max(semvers))

    @staticmethod
    def build_public_url(cdn_host: str, semver: str) -> HttpUrl:
        """Construct a public URL for the given semver folder."""
        # convention for framed widgets is a single index.html entrypoint
        if cdn_host == "" or semver == "":
            raise ValueError("Cannot build public URL for widget - host or semver is missing.")

        return HttpUrl(f"https://{cdn_host}/{semver}/index.html")

    @staticmethod
    def parse_sha256sums(contents: str) -> list[tuple[str, str]]:
        """Parse SHA256SUMS contents into a list of (sha256_hash, file_path) tuples.

        Line expectation is a 64 char hash, spaces, then file path - OR - hash, spaces, *path for
        binary mode files. Raises a ValueError on a malformed line.
        """
        entries: list[tuple[str, str]] = []

        for line_number, line in enumerate(contents.splitlines(), start=1):
            line = line.strip()

            if not line:
                continue

            # split on the first whitespace only; paths may contain spaces
            parts = line.split(maxsplit=1)

            if len(parts) != 2:
                # the robot said we should have the !r operator to display UTF-8 chars for debugging. sure.
                raise ValueError(f"Malformed SHA256SUMS line {line_number}: {line!r}")

            file_hash, file_path = parts

            # probably never will come up, but strip the binary-mode marker just in case
            file_path = file_path.removeprefix("*")

            # make sure the hash is 64 chars, and that each char is alphanumeric
            if len(file_hash) != 64 or not re.fullmatch(r"[0-9a-fA-F]{64}", file_hash):
                raise ValueError(f"Invalid SHA256 hash on line {line_number}: {file_hash!r}")

            entries.append((file_hash.lower(), file_path))

        return entries

    @staticmethod
    def verify_release_completeness(
        parsed_sha256: list[tuple[str, str]], files_from_gcs: list[str], release: str
    ) -> bool:
        """Verify all files in the parsed SHA256SUMS file were returned from/found in the GCS quarantine bucket."""
        # build a set of expected paths from the SHA256SUMS file
        expected_paths = {path for _, path in parsed_sha256}

        # double check the SHA256SUMS file was parsed and contained data
        if not expected_paths:
            return False

        # build a set of actual paths returned from GCS
        # the `not file.endswith` is a double check, but doesn't hurt here
        actual_paths = {
            file.removeprefix(f"{release}/") for file in files_from_gcs if not file.endswith("/")
        }

        # the list from GCS will include the SHA256SUMS file, so remove it from the set
        actual_paths.discard("SHA256SUMS")

        return actual_paths == expected_paths

    @staticmethod
    def verify_release_checksums(
        parsed_sha256: list[tuple[str, str]],
        local_files: list[str],
        release_dir: str,
        widget_id: str,
        release: str,
    ) -> bool:
        """Verify each downloaded release file's SHA256 hash matches its entry in SHA256SUMS.

        `local_files` are paths on the local file system, and `release_dir` is the local root of
        the release (paths in SHA256SUMS are relative to it). All files are checked so every
        failure is reported together. Returns False, and reports to Sentry, if any file is not
        listed in SHA256SUMS, cannot be read, or has a mismatched hash.
        """
        expected_hashes = {path: file_hash for file_hash, path in parsed_sha256}
        failures: dict[str, str] = {}

        for local_file in local_files:
            # convert the local path to the relative form used in SHA256SUMS,
            # e.g. "/tmp/abc/1.0.0/assets/foo.js" -> "assets/foo.js"
            relative_path = Path(local_file).relative_to(release_dir).as_posix()
            expected_hash = expected_hashes.get(relative_path)

            # should be caught by verify_release_completeness, but an unlisted file won't pass.
            if expected_hash is None:
                failures[relative_path] = "not listed in SHA256SUMS"
                continue

            # attempt to hash it.
            try:
                with open(local_file, "rb") as file:
                    actual_hash = hashlib.file_digest(file, "sha256").hexdigest()
            except OSError as ex:
                failures[relative_path] = f"unreadable: {ex}"
                continue

            if actual_hash != expected_hash:
                failures[relative_path] = f"expected {expected_hash}, got {actual_hash}"

        if failures:
            logger.info(
                "Framed widget release failed SHA256 verification",
                extra={"id": widget_id, "release": release, "failures": failures},
            )

            # send a single event per release with all failures, rather than one per file
            sentry_sdk.capture_message(
                f"{widget_id} release {release} failed SHA256 verification",
                level="error",
                scope=lambda scope: scope.set_context(
                    "sha256 verification failures",
                    {"id": widget_id, "release": release, "failures": failures},
                ),
            )

            return False

        return True
