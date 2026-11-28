import os
import shutil
import uuid
import sqlite3
import json
from datetime import datetime
from typing import List, Dict, Any
from . import models
from app import db

import asyncio
import aiofiles
import aiofiles.os as aios

from PIL import Image, ExifTags # Added ExifTags
import cv2

from app.core.config import CONFIG
MEDIA_FILES_BASE_PATH = CONFIG.get('media_files_path')
DEFAULT_DOWNLOAD_PATH = CONFIG.get('default_download_path')

THUMBNAIL_SIZE = (128, 128)
THUMBNAIL_DIR_NAME = ".thumbnails"

# --- Metadata Extraction Helpers ---
def _extract_image_metadata(source_path: str) -> dict:
    metadata = {'type': 'image'}
    try:
        img = Image.open(source_path)
        metadata['width'] = img.width
        metadata['height'] = img.height
        metadata['format'] = img.format
        metadata['mode'] = img.mode

        exif_data_raw = img.getexif() # getexif() is preferred
        if exif_data_raw:
            exif_data_processed = {}
            for tag_id, value in exif_data_raw.items():
                tag_name = ExifTags.TAGS.get(tag_id, tag_id)

                # Handle bytes values by trying to decode or representing as string
                if isinstance(value, bytes):
                    try:
                        value = value.decode('utf-8', errors='replace')
                    except UnicodeDecodeError:
                        value = str(value) # Fallback for non-decodable bytes

                if tag_name == 'GPSInfo':
                    # Store raw GPSInfo dict; further processing can be done by consumer
                    gps_info_processed = {}
                    if isinstance(value, dict):
                        for gps_tag_id, gps_value in value.items():
                            gps_tag_name = ExifTags.GPSTAGS.get(gps_tag_id, gps_tag_id)
                            gps_info_processed[gps_tag_name] = str(gps_value) # Convert to string for simplicity
                    exif_data_processed[str(tag_name)] = gps_info_processed
                elif isinstance(tag_name, str): # Ensure tag_name is a string key
                     # Limit value length to avoid overly large JSON strings
                    if isinstance(value, str) and len(value) > 256:
                        value = value[:253] + "..."
                    exif_data_processed[tag_name] = value
                else: # If tag_name is still an int (unknown tag)
                    exif_data_processed[str(tag_name)] = str(value)


            if exif_data_processed: # Add only if there's something to add
                 metadata['exif'] = exif_data_processed
        img.close()
    except FileNotFoundError:
        print(f"Error: Image file not found at {source_path} for metadata extraction.")
        metadata['error'] = "File not found"
    except Exception as e:
        print(f"Error extracting image metadata for {source_path}: {e}")
        metadata['error'] = str(e)
    return metadata

def _extract_video_metadata(source_path: str) -> dict:
    metadata = {'type': 'video'}
    cap = None
    try:
        cap = cv2.VideoCapture(source_path)
        if not cap.isOpened():
            print(f"Error: Could not open video file {source_path} for metadata extraction.")
            metadata['error'] = "Could not open video file"
            return metadata

        metadata['width'] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        metadata['height'] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        metadata['fps'] = fps
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        metadata['frame_count'] = frame_count
        if fps > 0:
            metadata['duration_seconds'] = frame_count / fps
        else:
            metadata['duration_seconds'] = 0

        # FourCC code
        fourcc_int = int(cap.get(cv2.CAP_PROP_FOURCC))
        fourcc_str = "".join([chr((fourcc_int >> 8 * i) & 0xFF) for i in range(4)])
        metadata['fourcc'] = fourcc_str.strip()

    except Exception as e:
        print(f"Error extracting video metadata for {source_path}: {e}")
        metadata['error'] = str(e)
    finally:
        if cap:
            cap.release()
    return metadata

# --- Core Operations ---
def _generate_id() -> str:
    return str(uuid.uuid4())

def _normalize_tags(tags: List[str] | None) -> List[str]:
    """Lower-cases, strips and de-duplicates tags, preserving order."""
    if not tags:
        return []
    seen = set()
    normalized = []
    for tag in tags:
        cleaned = (tag or "").strip().lower()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
    return normalized


def _get_or_create_tag_id(tag_name: str, cursor) -> int:
    """
    Returns the id of a tag, creating it if needed.

    The table is ``tags`` (snake_case, as created by the initial migration), not
    ``Tags``: the previous name did not exist, so every insert of a tagged media
    item raised ``no such table: Tags``.
    """
    normalized_tag_name = tag_name.strip().lower()
    if not normalized_tag_name:
        raise ValueError("Tag name cannot be empty.")
    cursor.execute("SELECT tag_id FROM tags WHERE tag_name = ?", (normalized_tag_name,))
    row = cursor.fetchone()
    if row:
        return row[0]
    cursor.execute("INSERT INTO tags (tag_name) VALUES (?)", (normalized_tag_name,))
    return cursor.lastrowid


def get_tags_for_media_item(media_item_id: str, cursor) -> List[str]:
    """
    Returns the tags of a media item.

    Tags are stored in the ``tags`` JSON column of ``media_items`` — the schema
    has no ``media_item_tags`` join table. Reading the column is both correct and
    cheaper than the join the previous version attempted against a table that
    does not exist.
    """
    cursor.execute("SELECT tags FROM media_items WHERE media_item_id = ?", (media_item_id,))
    row = cursor.fetchone()
    if not row or row[0] is None:
        return []
    raw = row[0]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    return sorted(str(tag) for tag in raw)

def _blocking_pil_image_thumbnail(source_path: str, thumb_dest_path: str, size: tuple[int, int]):
    try:
        img = Image.open(source_path)
        img.thumbnail(size)
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(thumb_dest_path, "JPEG")
        return True
    except Exception as e:
        print(f"Pillow: Error generating image thumbnail for {source_path}: {e}")
        return False

async def _generate_image_thumbnail(source_media_path: str, media_item_id: str) -> str | None:
    thumb_dir = os.path.join(MEDIA_FILES_BASE_PATH, THUMBNAIL_DIR_NAME)
    await aios.makedirs(thumb_dir, exist_ok=True)
    thumb_filename = f"{media_item_id}.jpg"
    thumb_dest_path_abs = os.path.join(thumb_dir, thumb_filename)
    loop = asyncio.get_event_loop()
    success = await loop.run_in_executor(None, _blocking_pil_image_thumbnail, source_media_path, thumb_dest_path_abs, THUMBNAIL_SIZE)
    if success:
        return os.path.join(THUMBNAIL_DIR_NAME, thumb_filename)
    return None

def _blocking_cv2_video_thumbnail(source_path: str, thumb_dest_path: str, size: tuple[int, int]):
    cap = None
    try:
        cap = cv2.VideoCapture(source_path)
        if not cap.isOpened():
            print(f"OpenCV: Could not open video file: {source_path}")
            return False
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(50, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) -1 ))
        ret, frame = cap.read()
        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame = cap.read()
        if ret:
            pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            pil_img.thumbnail(size)
            if pil_img.mode in ("RGBA", "P"):
                pil_img = pil_img.convert("RGB")
            pil_img.save(thumb_dest_path, "JPEG")
            return True
        else:
            print(f"OpenCV: Could not read frame from video: {source_path}")
            return False
    except Exception as e:
        print(f"OpenCV/Pillow: Error generating video thumbnail for {source_path}: {e}")
        return False
    finally:
        if cap: cap.release()

async def _generate_video_thumbnail(source_media_path: str, media_item_id: str) -> str | None:
    thumb_dir = os.path.join(MEDIA_FILES_BASE_PATH, THUMBNAIL_DIR_NAME)
    await aios.makedirs(thumb_dir, exist_ok=True)
    thumb_filename = f"{media_item_id}.jpg"
    thumb_dest_path_abs = os.path.join(thumb_dir, thumb_filename)
    loop = asyncio.get_event_loop()
    success = await loop.run_in_executor(None, _blocking_cv2_video_thumbnail, source_media_path, thumb_dest_path_abs, THUMBNAIL_SIZE)
    if success:
        return os.path.join(THUMBNAIL_DIR_NAME, thumb_filename)
    return None

async def add_video(title: str, description: str, filepath: str, uploader_user_id: str, tags: List[str] | None = None, metadata: Dict[str, Any] | None = None) -> models.VideoItem:
    if not await aios.path.exists(filepath):
        raise FileNotFoundError(f"Video file not found: {filepath}")
    if not uploader_user_id:
        raise ValueError("uploader_user_id is mandatory to add media.")

    item_id = _generate_id()
    _, extension = os.path.splitext(filepath)
    new_filename = f"{item_id}{extension}"
    new_media_filepath_abs = os.path.join(MEDIA_FILES_BASE_PATH, new_filename)
    new_media_filepath_rel = new_filename

    await aios.makedirs(MEDIA_FILES_BASE_PATH, exist_ok=True)
    thumbnail_rel_path = None
    extracted_metadata = {}
    try:
        async with aiofiles.open(filepath, 'rb') as src_f:
            async with aiofiles.open(new_media_filepath_abs, 'wb') as dest_f:
                while True:
                    chunk = await src_f.read(8192)
                    if not chunk: break
                    await dest_f.write(chunk)

        thumbnail_rel_path = await _generate_video_thumbnail(new_media_filepath_abs, item_id)
        # Extract metadata after successful file copy
        extracted_metadata = _extract_video_metadata(new_media_filepath_abs)

    except Exception as e_copy:
        print(f"Error during async file copy/thumb for {filepath}: {e_copy}")
        if await aios.path.exists(new_media_filepath_abs):
            try: await aios.remove(new_media_filepath_abs)
            except OSError as oe: print(f"Error cleaning up file {new_media_filepath_abs}: {oe}")
        raise

    # Combine provided metadata with extracted metadata
    final_metadata = metadata if metadata is not None else {}
    final_metadata.update(extracted_metadata) # Extracted data (like dimensions) can augment or override

    video_item_model = models.VideoItem(id=item_id, title=title, description=description, filepath=new_media_filepath_rel, tags=tags, thumbnail_path=thumbnail_rel_path, metadata=final_metadata)

    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        now_iso = datetime.utcnow().isoformat()
        metadata_json_str = json.dumps(video_item_model.metadata) if video_item_model.metadata else None

        cursor.execute(
            """INSERT INTO media_items (media_item_id, title, description, item_type, filepath, url, uploader_user_id, created_at, updated_at, thumbnail_path, media_metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (video_item_model.id, video_item_model.title, video_item_model.description,
             video_item_model.item_type, video_item_model.filepath, None, uploader_user_id,
             now_iso, now_iso, video_item_model.thumbnail_path, metadata_json_str)
        )
        # Tags live in the JSON ``tags`` column of ``media_items``; there is no
        # ``media_item_tags`` join table in the schema. The previous code
        # inserted into that missing table, so adding a tagged video always
        # failed with "no such table: MediaItemTags".
        normalized_tags = _normalize_tags(video_item_model.tags)
        video_item_model.tags = normalized_tags
        cursor.execute(
            "UPDATE media_items SET tags = ? WHERE media_item_id = ?",
            (json.dumps(normalized_tags), video_item_model.id),
        )
        conn.commit()
    except sqlite3.Error as e_db:
        if conn: conn.rollback()
        print(f"Database error in add_video: {e_db}")
        raise
    finally:
        if conn: conn.close()
    return video_item_model

async def add_image(title: str, description: str, filepath: str, uploader_user_id: str, tags: List[str] | None = None, metadata: Dict[str, Any] | None = None) -> models.ImageItem:
    if not await aios.path.exists(filepath):
        raise FileNotFoundError(f"Image file not found: {filepath}")
    if not uploader_user_id:
        raise ValueError("uploader_user_id is mandatory to add media.")

    item_id = _generate_id()
    _, extension = os.path.splitext(filepath)
    new_filename = f"{item_id}{extension}"
    new_media_filepath_abs = os.path.join(MEDIA_FILES_BASE_PATH, new_filename)
    new_media_filepath_rel = new_filename

    await aios.makedirs(MEDIA_FILES_BASE_PATH, exist_ok=True)
    thumbnail_rel_path = None
    extracted_metadata = {}
    try:
        async with aiofiles.open(filepath, 'rb') as src_f:
            async with aiofiles.open(new_media_filepath_abs, 'wb') as dest_f:
                while True:
                    chunk = await src_f.read(8192)
                    if not chunk: break
                    await dest_f.write(chunk)
        thumbnail_rel_path = await _generate_image_thumbnail(new_media_filepath_abs, item_id)
        extracted_metadata = _extract_image_metadata(new_media_filepath_abs)
    except Exception as e_copy:
        print(f"Error during async file copy/thumb for {filepath}: {e_copy}")
        if await aios.path.exists(new_media_filepath_abs):
            try: await aios.remove(new_media_filepath_abs)
            except OSError as oe: print(f"Error cleaning up file {new_media_filepath_abs}: {oe}")
        raise

    final_metadata = metadata if metadata is not None else {}
    final_metadata.update(extracted_metadata)

    image_item_model = models.ImageItem(id=item_id, title=title, description=description, filepath=new_media_filepath_rel, tags=tags, thumbnail_path=thumbnail_rel_path, metadata=final_metadata)

    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        now_iso = datetime.utcnow().isoformat()
        metadata_json_str = json.dumps(image_item_model.metadata) if image_item_model.metadata else None

        cursor.execute(
            """INSERT INTO media_items (media_item_id, title, description, item_type, filepath, url, uploader_user_id, created_at, updated_at, thumbnail_path, media_metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (image_item_model.id, image_item_model.title, image_item_model.description,
             image_item_model.item_type, image_item_model.filepath, None, uploader_user_id,
             now_iso, now_iso, image_item_model.thumbnail_path, metadata_json_str)
        )
        normalized_tags = _normalize_tags(image_item_model.tags)
        image_item_model.tags = normalized_tags
        cursor.execute(
            "UPDATE media_items SET tags = ? WHERE media_item_id = ?",
            (json.dumps(normalized_tags), image_item_model.id),
        )
        conn.commit()
    except sqlite3.Error as e_db:
        if conn: conn.rollback()
        print(f"Database error in add_image: {e_db}")
        raise
    finally:
        if conn: conn.close()
    return image_item_model

def add_link(title: str, description: str, url: str, uploader_user_id: str, tags: List[str] | None = None, metadata: Dict[str, Any] | None = None) -> models.LinkItem:
    if not uploader_user_id:
        raise ValueError("uploader_user_id is mandatory to add media.")
    item_id = _generate_id()
    # For links, metadata might include info fetched from the URL, but that's out of scope for auto-extraction here.
    final_metadata = metadata if metadata is not None else {}
    # No specific auto-extraction for links, so final_metadata is just user-provided metadata.
    link_item_model = models.LinkItem(id=item_id, title=title, description=description, url=url, tags=tags, thumbnail_path=None, metadata=final_metadata)
    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        now_iso = datetime.utcnow().isoformat()
        metadata_json_str = json.dumps(link_item_model.metadata) if link_item_model.metadata else None
        cursor.execute(
            """INSERT INTO media_items (media_item_id, title, description, item_type, filepath, url, uploader_user_id, created_at, updated_at, thumbnail_path, media_metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (link_item_model.id, link_item_model.title, link_item_model.description,
             link_item_model.item_type, None, link_item_model.url, uploader_user_id,
             now_iso, now_iso, None, metadata_json_str)
        )
        normalized_tags = _normalize_tags(link_item_model.tags)
        link_item_model.tags = normalized_tags
        cursor.execute(
            "UPDATE media_items SET tags = ? WHERE media_item_id = ?",
            (json.dumps(normalized_tags), link_item_model.id),
        )
        conn.commit()
    except sqlite3.Error as e:
        if conn: conn.rollback()
        print(f"Database error in add_link: {e}")
        raise
    finally:
        if conn: conn.close()
    return link_item_model

def _build_media_where(
    filter_tags: List[str] | None = None,
    filter_type: str | None = None,
    filter_by_uploader_id: str | None = None,
    query: str | None = None,
    created_after: str | None = None,
    created_before: str | None = None,
    updated_after: str | None = None,
    updated_before: str | None = None,
) -> tuple[str, list]:
    """
    Builds the shared ``WHERE`` clause of the media listings.

    Kept in one place so ``list_media`` and ``search_media`` cannot drift apart,
    and so the ``COUNT(*)`` of a page is computed on exactly the same predicate
    as the page itself — a total that disagrees with its rows is worse than no
    total at all.
    """
    where_clauses: list[str] = []
    params: list = []

    if filter_tags:
        normalized_filter_tags = [tag.strip().lower() for tag in filter_tags if tag.strip()]
        # Tags are a JSON array on the row itself, so the filter is a LIKE on
        # the serialised column. The previous version joined
        # ``MediaItemTags``/``Tags``, two tables that do not exist, so any
        # tag-filtered listing raised "no such table".
        for tag_name in normalized_filter_tags:
            where_clauses.append("LOWER(m.tags) LIKE ?")
            params.append(f'%"{tag_name}"%')
    if filter_type:
        where_clauses.append("m.item_type = ?")
        params.append(filter_type)
    if filter_by_uploader_id:
        where_clauses.append("m.uploader_user_id = ?")
        params.append(filter_by_uploader_id)
    if query and not query.isspace():
        normalized_query = f"%{query.lower()}%"
        where_clauses.append("(LOWER(m.title) LIKE ? OR LOWER(m.description) LIKE ?)")
        params.extend([normalized_query, normalized_query])
    if created_after:
        where_clauses.append("m.created_at >= ?")
        params.append(created_after)
    if created_before:
        # A bare date means "up to the end of that day", not "up to midnight".
        adjusted = created_before
        if len(created_before) == 10:
            adjusted = f"{created_before}T23:59:59.999Z"
        where_clauses.append("m.created_at <= ?")
        params.append(adjusted)
    if updated_after:
        where_clauses.append("m.updated_at >= ?")
        params.append(updated_after)
    if updated_before:
        adjusted = updated_before
        if len(updated_before) == 10:
            adjusted = f"{updated_before}T23:59:59.999Z"
        where_clauses.append("m.updated_at <= ?")
        params.append(adjusted)

    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    return where_sql, params


def _rows_to_media_items(rows, cursor) -> list[models.MediaItem]:
    """Rebuilds the media objects from raw rows, skipping malformed ones."""
    media_items_objects = []
    for row_data in rows:
        item_dict = dict(row_data)
        item_dict['tags'] = get_tags_for_media_item(item_dict['media_item_id'], cursor)
        if 'item_type' in item_dict and 'type' not in item_dict:
            item_dict['type'] = item_dict['item_type']
        try:
            media_items_objects.append(models.MediaItem.from_dict(item_dict))
        except ValueError as e:
            print(
                f"Error reconstructing media item from DB row: {e}. "
                f"Skipping item ID: {item_dict.get('media_item_id')}"
            )
    return media_items_objects


def list_media(
    filter_tags: List[str] | None = None,
    filter_type: str | None = None,
    filter_by_uploader_id: str | None = None,
    skip: int = 0,
    limit: int | None = None,
) -> list[models.MediaItem]:
    """
    Lists media items, filtered and paginated **in SQL**.

    The listing used to load every row and let the caller slice the result in
    Python. The filters and the page window are now part of the query, so a
    library with thousands of items costs one page of rows, not the whole table.
    ``limit=None`` keeps the previous "everything" behaviour for the desktop
    callers that still rely on it.
    """
    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        where_sql, params = _build_media_where(
            filter_tags=filter_tags,
            filter_type=filter_type,
            filter_by_uploader_id=filter_by_uploader_id,
        )
        sql = f"SELECT m.* FROM media_items m{where_sql} ORDER BY m.created_at DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = params + [int(limit), int(skip)]
        cursor.execute(sql, tuple(params))
        return _rows_to_media_items(cursor.fetchall(), cursor)
    except sqlite3.Error as e:
        print(f"Database error in list_media: {e}")
        return []
    finally:
        if conn: conn.close()


def count_media(
    filter_tags: List[str] | None = None,
    filter_type: str | None = None,
    filter_by_uploader_id: str | None = None,
    query: str | None = None,
    created_after: str | None = None,
    created_before: str | None = None,
    updated_after: str | None = None,
    updated_before: str | None = None,
) -> int:
    """
    Counts the media items matching the same filters as the listing.

    The API needs a total to paginate; computing it with ``COUNT(*)`` on the
    shared predicate is what keeps ``total`` and the returned page consistent.
    """
    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        where_sql, params = _build_media_where(
            filter_tags=filter_tags,
            filter_type=filter_type,
            filter_by_uploader_id=filter_by_uploader_id,
            query=query,
            created_after=created_after,
            created_before=created_before,
            updated_after=updated_after,
            updated_before=updated_before,
        )
        cursor.execute(f"SELECT COUNT(*) FROM media_items m{where_sql}", tuple(params))
        row = cursor.fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error as e:
        print(f"Database error in count_media: {e}")
        return 0
    finally:
        if conn: conn.close()

def search_media(
    query: str | None = None,
    created_after: str | None = None,
    created_before: str | None = None,
    updated_after: str | None = None,
    updated_before: str | None = None,
    filter_by_uploader_id: str | None = None,
    skip: int = 0,
    limit: int | None = None,
) -> list[models.MediaItem]:
    """
    Searches media items, filtered and paginated **in SQL**.

    Shares its predicate with ``list_media`` / ``count_media`` through
    ``_build_media_where``, so a search page and its total can never disagree.
    An empty search (no criterion at all) still returns nothing, as before: the
    caller who wants everything calls ``list_media``.
    """
    if not query and not created_after and not created_before and \
       not updated_after and not updated_before and not filter_by_uploader_id:
        return []

    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        where_sql, params = _build_media_where(
            filter_by_uploader_id=filter_by_uploader_id,
            query=query,
            created_after=created_after,
            created_before=created_before,
            updated_after=updated_after,
            updated_before=updated_before,
        )
        sql = f"SELECT m.* FROM media_items m{where_sql} ORDER BY m.created_at DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = params + [int(limit), int(skip)]
        cursor.execute(sql, tuple(params))
        return _rows_to_media_items(cursor.fetchall(), cursor)
    except sqlite3.Error as e:
        print(f"Database error in search_media: {e}")
        return []
    finally:
        if conn: conn.close()

def get_media_items_by_ids(ids: list[str]) -> list[models.MediaItem]:
    if not ids: return []
    media_items_objects = []
    conn = None
    try:
        conn = db.get_raw_sqlite_connection()
        cursor = conn.cursor()
        placeholders = ','.join('?' for _ in ids)
        sql = f"SELECT * FROM media_items WHERE media_item_id IN ({placeholders}) ORDER BY created_at DESC"
        cursor.execute(sql, tuple(ids))
        rows = cursor.fetchall()
        for row_data in rows:
            item_dict = dict(row_data)
            item_tags = get_tags_for_media_item(item_dict['media_item_id'], cursor)
            item_dict['tags'] = item_tags
            if 'item_type' in item_dict and 'type' not in item_dict:
                item_dict['type'] = item_dict['item_type']
            try:
                media_items_objects.append(models.MediaItem.from_dict(item_dict))
            except ValueError as e:
                print(f"Error reconstructing media item in get_media_items_by_ids: {e}. Skipping item ID: {item_dict.get('media_item_id')}")
    except sqlite3.Error as e:
        print(f"Database error in get_media_items_by_ids: {e}")
    finally:
        if conn: conn.close()
    return media_items_objects

async def download_selected_media(selected_ids: list[str], download_path: str) -> list[str]:
    if not selected_ids: return []
    media_items_to_download = get_media_items_by_ids(selected_ids)
    if not media_items_to_download: return []
    await aios.makedirs(download_path, exist_ok=True)
    downloaded_file_paths = []
    link_file_data = []
    for item in media_items_to_download:
        if isinstance(item, (models.VideoItem, models.ImageItem)):
            source_file_abs_path = os.path.join(MEDIA_FILES_BASE_PATH, item.filepath) if item.filepath else None
            if source_file_abs_path and await aios.path.exists(source_file_abs_path):
                try:
                    base_filename = os.path.basename(item.filepath)
                    destination_path = os.path.join(download_path, base_filename)
                    async with aiofiles.open(source_file_abs_path, 'rb') as src_f:
                        async with aiofiles.open(destination_path, 'wb') as dest_f:
                            while True:
                                chunk = await src_f.read(8192)
                                if not chunk: break
                                await dest_f.write(chunk)
                    downloaded_file_paths.append(destination_path)
                except Exception as e:
                    print(f"Error copying file {source_file_abs_path} for item ID {item.id}: {e}")
            else:
                print(f"Filepath for item ID {item.id} not found or invalid: {source_file_abs_path}")
        elif isinstance(item, models.LinkItem):
            if hasattr(item, 'url') and item.url:
                tags_str = f"Tags: {', '.join(sorted(item.tags))}" if item.tags else "Tags: None"
                link_file_data.append(f"Title: {item.title}\nURL: {item.url}\n{tags_str}\nMetadata: {json.dumps(item.metadata)}\n")
            else:
                print(f"URL for item ID {item.id} not found or None.")
    if link_file_data:
        links_file_path = os.path.join(download_path, "downloaded_links.txt")
        try:
            async with aiofiles.open(links_file_path, 'w', encoding='utf-8') as f:
                await f.write("\n---\n".join(link_file_data))
            downloaded_file_paths.append(links_file_path)
        except Exception as e:
            print(f"Error writing links file to {links_file_path}: {e}")
    return downloaded_file_paths

def share_media_by_email(selected_ids: list[str], recipient_email: str) -> str:
    items = get_media_items_by_ids(selected_ids)
    if not items:
        return f"No media items found for IDs: {selected_ids}."
    items_details = []
    for item in items:
        details = f"ID: {item.id}, Title: {item.title}, Type: {item.item_type}"
        if item.tags:
            details += f", Tags: {', '.join(sorted(item.tags))}" # Sort tags
        if item.metadata:
            details += f", Metadata: {json.dumps(item.metadata)}"
        items_details.append(details)
    message = (
        f"Attempting to share {len(items)} media item(s) to {recipient_email}:\n" +
        "\n".join(items_details) +
        "\nEmail functionality is not fully implemented in this backend module."
    )
    print(message)
    return f"Placeholder: Email sharing process initiated for {len(items)} items to {recipient_email}."

def share_media_by_whatsapp(selected_ids: list[str], recipient_phone: str) -> str:
    items = get_media_items_by_ids(selected_ids)
    if not items:
        return f"No media items found for IDs: {selected_ids}."
    items_details = []
    for item in items:
        details = f"ID: {item.id}, Title: {item.title}, Type: {item.item_type}"
        if item.tags:
            details += f", Tags: {', '.join(sorted(item.tags))}" # Sort tags
        if item.metadata:
            details += f", Metadata: {json.dumps(item.metadata)}"
        items_details.append(details)
    message = (
        f"Attempting to share {len(items)} media item(s) to WhatsApp user {recipient_phone}:\n" +
        "\n".join(items_details) +
        "\nWhatsApp functionality is not fully implemented and may require specific API integrations."
    )
    print(message)
    return f"Placeholder: WhatsApp sharing process initiated for {len(items)} items to {recipient_phone}."