"""
Media library API.

The media manager (``app/media_manager``) had **no HTTP surface at all**: it was
reachable only from the PyQt5 dialogs, so a project's photos and videos could not
be listed, searched or uploaded from the platform. This router exposes it with
the same shape as the other modules:

* a module gate on every route (``require_module_read`` / ``require_module_write``
  on the ``media`` policy);
* filters and pagination **in SQL** (``list_media`` / ``search_media`` /
  ``count_media``), so the response carries ``total`` / ``count`` / ``has_more``
  and a large library costs one page of rows.

Uploads are accepted as multipart files and written through the media manager,
which copies the file into the media directory, generates a thumbnail and
extracts the metadata. The uploader is always the authenticated user.
"""

from __future__ import annotations

import logging
import os
import tempfile
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.media_manager import operations as media_operations
from app.security.access import require_module_read, require_module_write

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/media",
    tags=["Media Library"],
)


# --- Response models ---


class MediaItemOut(BaseModel):
    """One media item, in the shape the media manager produces."""

    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    description: Optional[str] = None
    type: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    thumbnail_path: Optional[str] = None
    metadata: dict = Field(default_factory=dict)
    filepath: Optional[str] = None
    url: Optional[str] = None


class MediaPage(BaseModel):
    """A page of media items plus the pagination envelope."""

    items: List[MediaItemOut]
    total: int
    count: int
    skip: int
    limit: int
    has_more: bool


def _to_out(item) -> MediaItemOut:
    return MediaItemOut(**item.to_dict())


# --- Routes ---


@router.get(
    "",
    response_model=MediaPage,
    dependencies=[Depends(require_module_read("media"))],
    summary="List the media library (SQL filters + pagination)",
)
def list_media_api(
    item_type: Optional[str] = Query(None, description="Filter by item type (image, video, link)"),
    tags: Optional[str] = Query(None, description="Comma-separated tag filter (all must match)"),
    uploader_user_id: Optional[str] = Query(None, description="Filter by uploader"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
):
    """
    Lists media items.

    The filters and the page window are applied by SQL (``WHERE`` / ``LIMIT`` /
    ``OFFSET``) and ``total`` is a ``COUNT(*)`` on the same predicate, so the
    total and the returned page always agree.
    """
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None

    items = media_operations.list_media(
        filter_tags=tag_list,
        filter_type=item_type,
        filter_by_uploader_id=uploader_user_id,
        skip=skip,
        limit=limit,
    )
    total = media_operations.count_media(
        filter_tags=tag_list,
        filter_type=item_type,
        filter_by_uploader_id=uploader_user_id,
    )
    return MediaPage(
        items=[_to_out(i) for i in items],
        total=total,
        count=len(items),
        skip=skip,
        limit=limit,
        has_more=skip + len(items) < total,
    )


@router.get(
    "/search",
    response_model=MediaPage,
    dependencies=[Depends(require_module_read("media"))],
    summary="Search the media library (SQL filters + pagination)",
)
def search_media_api(
    q: Optional[str] = Query(None, description="Free-text search on title and description"),
    created_after: Optional[str] = Query(None, description="ISO date/datetime lower bound"),
    created_before: Optional[str] = Query(None, description="ISO date/datetime upper bound"),
    updated_after: Optional[str] = Query(None),
    updated_before: Optional[str] = Query(None),
    uploader_user_id: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
):
    """
    Searches media items.

    At least one criterion is required — an empty search returns an empty page
    rather than the whole library (use ``GET /api/media`` for that).
    """
    items = media_operations.search_media(
        query=q,
        created_after=created_after,
        created_before=created_before,
        updated_after=updated_after,
        updated_before=updated_before,
        filter_by_uploader_id=uploader_user_id,
        skip=skip,
        limit=limit,
    )
    total = media_operations.count_media(
        query=q,
        created_after=created_after,
        created_before=created_before,
        updated_after=updated_after,
        updated_before=updated_before,
        filter_by_uploader_id=uploader_user_id,
    )
    return MediaPage(
        items=[_to_out(i) for i in items],
        total=total,
        count=len(items),
        skip=skip,
        limit=limit,
        has_more=skip + len(items) < total,
    )


@router.get(
    "/{media_item_id}",
    response_model=MediaItemOut,
    dependencies=[Depends(require_module_read("media"))],
    summary="Read one media item",
)
def get_media_item_api(media_item_id: str):
    """Returns one media item, or 404 when it does not exist."""
    items = media_operations.get_media_items_by_ids([media_item_id])
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "media_item_not_found", "detail": f"No media item '{media_item_id}'."},
        )
    return _to_out(items[0])


@router.post(
    "/upload",
    response_model=MediaItemOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_module_write("media"))],
    summary="Upload an image or a video into the media library",
)
async def upload_media_api(
    file: UploadFile = File(...),
    title: str = Form(...),
    description: str = Form(""),
    tags: str = Form("", description="Comma-separated tags"),
    current_user=Depends(require_module_write("media")),
):
    """
    Uploads a file into the media library.

    The uploader is the authenticated user — it is never taken from the request,
    so a caller cannot attribute an upload to someone else. The file is streamed
    to a temporary path and handed to the media manager, which owns the copy,
    the thumbnail and the metadata extraction.
    """
    content_type = (file.content_type or "").lower()
    if content_type.startswith("image/"):
        kind = "image"
    elif content_type.startswith("video/"):
        kind = "video"
    else:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "code": "unsupported_media_type",
                "detail": f"Only images and videos can be uploaded (got '{file.content_type}').",
            },
        )

    suffix = os.path.splitext(file.filename or "")[1]
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    os.close(tmp_fd)
    try:
        with open(tmp_path, "wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)

        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
        try:
            if kind == "image":
                item = await media_operations.add_image(
                    title=title,
                    description=description,
                    filepath=tmp_path,
                    uploader_user_id=current_user.user_id,
                    tags=tag_list,
                )
            else:
                item = await media_operations.add_video(
                    title=title,
                    description=description,
                    filepath=tmp_path,
                    uploader_user_id=current_user.user_id,
                    tags=tag_list,
                )
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "media_upload_rejected", "detail": str(exc)},
            ) from exc
        return _to_out(item)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@router.post(
    "/links",
    response_model=MediaItemOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_module_write("media"))],
    summary="Add a link to the media library",
)
def add_media_link_api(
    title: str = Form(...),
    url: str = Form(...),
    description: str = Form(""),
    tags: str = Form(""),
    current_user=Depends(require_module_write("media")),
):
    """Adds a link item; the uploader is the authenticated user."""
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
    try:
        item = media_operations.add_link(
            title=title,
            description=description,
            url=url,
            uploader_user_id=current_user.user_id,
            tags=tag_list,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "media_link_rejected", "detail": str(exc)},
        ) from exc
    return _to_out(item)
