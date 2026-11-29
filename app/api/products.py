from fastapi import APIRouter, HTTPException, Depends, Body, Query, Path, Request
from typing import List, Optional, Dict, Any
import os # For URL construction if base URL comes from env

# Assuming db is structured to allow from db import cruds or similar
# Or from ..db import cruds if api is a subdir of a main app package
# For this subtask, let's assume db.cruds gives access to modules
from app.db.cruds.products import products_crud
from app.db.cruds.products import product_media_links_crud
from .models import ( # Relative import from parent models.py
    ProductResponse, ProductCreate, ProductUpdate, ProductBase, ProductPage,
    LinkMediaToProductRequest, ProductImageLinkResponse, ProductImageLinkUpdateRequest,
    ReorderProductMediaLinksRequest,
    UserInDB # For authentication
)
from .auth import get_current_active_user # Assuming auth is in the same directory
from app.security.access import require_module_read, require_module_write

router = APIRouter(
    prefix="/api/products",
    tags=["Products"],
    responses={404: {"description": "Not found"}},
)

# Configuration for media URLs (ideally from environment or config file)
# Example: MEDIA_BASE_URL = os.getenv("MEDIA_BASE_URL", "/media_files/")
# For simplicity in subtask, we might hardcode or skip if filepaths are served directly by another mechanism.
# Let's assume for now consumers of the API know how to prefix relative paths.
# Or, we can construct them here if a base URL is known. Let's try to construct them.

def construct_media_url(request: Request, relative_path: Optional[str]) -> Optional[str]:
    if not relative_path:
        return None
    # Example: if relative_path is "image_uuid.jpg" and MEDIA_FILES_BASE_PATH from config
    # points to a directory served at "/media", then URL is "/media/image_uuid.jpg".
    # For this example, let's assume a static path prefix.
    # A more robust solution would use app config.
    # Using request.base_url to build absolute URLs if needed, or just relative paths.
    # For now, let's return the path relative to a hypothetical /media_assets/ endpoint/dir.
    # This part is highly dependent on how static files are served.
    # A common pattern is to have a config for MEDIA_URL_PREFIX.
    media_url_prefix = "/static_media_placeholder/" # Placeholder
    return f"{media_url_prefix}{relative_path.lstrip('/')}"


def format_product_response(db_product: Dict[str, Any], request: Request) -> ProductResponse:
    # Helper to format DB output to Pydantic model, especially for media_links URLs
    media_links_response = []
    if db_product.get('media_links'):
        for link_data in db_product['media_links']:
            media_links_response.append(ProductImageLinkResponse(
                link_id=link_data['link_id'],
                media_item_id=link_data['media_item_id'],
                display_order=link_data['display_order'],
                alt_text=link_data['alt_text'],
                image_url=construct_media_url(request, link_data.get('media_filepath')),
                thumbnail_url=construct_media_url(request, link_data.get('media_thumbnail_path')),
                media_title=link_data.get('media_title')
            ))

    # Create the ProductResponse object
    # Ensure ProductBase is defined or imported if used here. Assuming it's imported from ..models
    product_data_for_model = {key: db_product[key] for key in ProductBase.__fields__ if key in db_product}
    product_data_for_model['product_id'] = db_product['product_id'] # Ensure product_id is included

    return ProductResponse(
        **product_data_for_model,
        media_links=media_links_response
    )

# --- Product CRUD Endpoints ---
@router.post("", response_model=ProductResponse, status_code=201,
             dependencies=[Depends(require_module_write("products"))])
async def create_product_api(
    request: Request,
    product: ProductCreate,
    current_user: UserInDB = Depends(get_current_active_user)
):
    # product_data should not contain product_id as it's auto-generated
    product_dict = product.dict(exclude_unset=True)
    db_product_result = products_crud.add_product(product_data=product_dict) # Updated CRUD returns a dict

    if not db_product_result.get('success'):
        error_detail = db_product_result.get('error', "Failed to create product. Check for duplicate name/language or invalid data.")
        raise HTTPException(status_code=400, detail=error_detail)

    db_product_id = db_product_result.get('id')
    if db_product_id is None: # Should ideally not happen if success is true
        raise HTTPException(status_code=500, detail="Product creation succeeded but no ID was returned.")

    created_product = products_crud.get_product_by_id(product_id=db_product_id)
    if not created_product:
        raise HTTPException(status_code=500, detail="Product created but could not be retrieved.") # Should not happen
    return format_product_response(created_product, request)

@router.get("/{product_id}", response_model=ProductResponse,
            dependencies=[Depends(require_module_read("products"))])
async def get_product_api(
    request: Request,
    product_id: int = Path(..., description="The ID of the product to retrieve"),
    current_user: UserInDB = Depends(get_current_active_user) # Optional auth
):
    db_product = products_crud.get_product_by_id(product_id=product_id)
    if db_product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return format_product_response(db_product, request)

@router.get("/code/{product_code}", response_model=ProductResponse,
            dependencies=[Depends(require_module_read("products"))])
async def get_product_by_code_api(
    request: Request,
    product_code: str = Path(..., description="The product code of the product to retrieve"),
    current_user: UserInDB = Depends(get_current_active_user) # Optional auth
):
    # products_crud functions are decorated with @_manage_conn
    db_product = products_crud.get_product_by_code(product_code=product_code)
    if db_product is None:
        raise HTTPException(status_code=404, detail=f"Product with code '{product_code}' not found")
    # The current format_product_response uses ProductBase from ..models which is fine.
    return format_product_response(db_product, request)

@router.get("", response_model=ProductPage,
            dependencies=[Depends(require_module_read("products"))])
async def get_all_products_api(
    request: Request,
    *,
    category: Optional[str] = Query(None),
    language_code: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    search: Optional[str] = Query(None, description="Case-insensitive match on the product name"),
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of records"),
    current_user: UserInDB = Depends(get_current_active_user)
):
    """
    Lists products with the filters and the pagination applied **in SQL**.

    The response carries ``total`` (every matching row, before pagination) and
    ``has_more``, so a client can build a real pager. ``category`` and
    ``language_code`` used to be accepted and silently ignored; they now filter.
    """
    filters = {}
    if category is not None: filters['category'] = category
    if language_code is not None: filters['language_code'] = language_code
    if is_active is not None: filters['is_active'] = is_active
    if search: filters['search'] = search

    db_products = products_crud.get_all_products(filters=filters or None, skip=skip, limit=limit)
    total = products_crud.count_products(filters=filters or None)

    return {
        "products": [format_product_response(p, request) for p in db_products],
        "total": total,
        "count": len(db_products),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(db_products) < total,
    }


@router.put("/{product_id}", response_model=ProductResponse,
            dependencies=[Depends(require_module_write("products"))])
async def update_product_api(
    product_id: int,
    request: Request,
    product_update: ProductUpdate,
    current_user: UserInDB = Depends(get_current_active_user)
):
    update_data = product_update.dict(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No update data provided.")

    # ``update_product`` returns a bool (True when a row was changed), which is
    # what the GUI callers rely on. The API used to call ``.get('success')`` on
    # it and raised ``AttributeError: 'bool' object has no attribute 'get'`` on
    # every PUT.
    updated = products_crud.update_product(product_id=product_id, update_data=update_data)

    if not updated:
        # Distinguish "no such product" (404) from "nothing to change" (200).
        existing_product_check = products_crud.get_product_by_id(product_id=product_id)
        if not existing_product_check:
            raise HTTPException(status_code=404, detail="Product not found, cannot update.")
        # The product exists: either the payload matched the stored values, or
        # the write failed. Re-read and return the current state; a genuine
        # database error is logged by the CRUD.
        current = products_crud.get_product_by_id(product_id=product_id)
        if current:
            return format_product_response(current, request)
        raise HTTPException(status_code=400, detail="Failed to update product.")

    # If success is true, but updated_count is 0, it means the data sent was identical to existing data.
    # Still, we should fetch and return the product.
    # if update_result.get('updated_count', 0) == 0:
    #     pass # Not necessarily an error, could be no change in data.

    updated_product = products_crud.get_product_by_id(product_id=product_id)
    if not updated_product:
         # This should not happen if update was successful.
         raise HTTPException(status_code=404, detail="Product not found after update attempt.")
    return format_product_response(updated_product, request)

@router.delete("/{product_id}", status_code=204,
               dependencies=[Depends(require_module_write("products"))])
async def delete_product_api(
    product_id: int,
    current_user: UserInDB = Depends(get_current_active_user)
):
    # Consider implications: what happens to linked media items?
    # The DB schema for ProductMediaLinks has ON DELETE CASCADE for product_id,
    # so links will be auto-deleted. MediaItems themselves are not deleted.
    existing_product = products_crud.get_product_by_id(product_id=product_id, include_deleted=True) # Check if product exists (even if soft-deleted)
    if not existing_product:
        raise HTTPException(status_code=404, detail="Product not found")

    if existing_product.get('is_deleted') == 1 or existing_product.get('is_deleted') is True: # Already soft deleted
        # Optionally, you could return a 204 still, or a specific message.
        # For idempotency, returning 204 is fine.
        return # No content for 204

    delete_result = products_crud.delete_product(product_id=product_id) # This is a soft delete

    if not delete_result.get('success'):
        error_detail = delete_result.get('error', "Failed to delete product.")
        # If product was found initially, this means a DB error during delete.
        raise HTTPException(status_code=500, detail=error_detail)
    return # No content for 204


# --- Product Media Links Endpoints ---

@router.post("/{product_id}/media_links", response_model=ProductImageLinkResponse, status_code=201,
             dependencies=[Depends(require_module_write("products"))])
async def link_media_to_product_api(
    product_id: int,
    request_obj: Request,
    link_request: LinkMediaToProductRequest,
    current_user: UserInDB = Depends(get_current_active_user)
):
    # Check if product exists
    db_product = products_crud.get_product_by_id(product_id=product_id)
    if not db_product:
        raise HTTPException(status_code=404, detail="Product not found")

    # TODO: Check if media_item_id exists in MediaItems table (optional, for robustness)

    link_id = product_media_links_crud.link_media_to_product(
        product_id=product_id,
        media_item_id=link_request.media_item_id,
        display_order=link_request.display_order,
        alt_text=link_request.alt_text
    )
    if link_id is None:
        raise HTTPException(status_code=400, detail="Failed to link media to product. Media may already be linked or invalid IDs.")

    # Retrieve the newly created link with joined MediaItem details for response
    # Need a CRUD function like get_media_link_details_by_link_id that joins with MediaItems
    # For now, let's use get_media_links_for_product and find the one we just added.
    # This is not ideal. A direct fetch of the created link with media details would be better.
    # Let's assume get_media_link_by_link_id exists in product_media_links_crud
    # and we enhance it or add another to fetch joined data.
    # The `get_media_links_for_product` returns a list, we need one item.
    # A new function `get_detailed_media_link_by_id(link_id)` would be good.
    # For now, let's construct the response manually or from get_media_link_by_ids if sufficient.

    # Simplified: refetch all and find by media_item_id (assuming it's unique for the product)
    all_links = product_media_links_crud.get_media_links_for_product(product_id)
    newly_linked_info = next((l for l in all_links if l['media_item_id'] == link_request.media_item_id and l['link_id'] == link_id), None)

    if not newly_linked_info:
         # Fallback if the above doesn't work as expected (e.g. no media_filepath)
         # This means the get_media_links_for_product didn't return enough info for ProductImageLinkResponse
         # which requires media_filepath and media_thumbnail_path.
         # The `get_media_links_for_product` in the CRUD subtask was designed to join and get these.
        raise HTTPException(status_code=500, detail="Media linked, but could not retrieve link details for response.")

    return ProductImageLinkResponse(
        link_id=newly_linked_info['link_id'],
        media_item_id=newly_linked_info['media_item_id'],
        display_order=newly_linked_info['display_order'],
        alt_text=newly_linked_info['alt_text'],
        image_url=construct_media_url(request_obj, newly_linked_info.get('media_filepath')),
        thumbnail_url=construct_media_url(request_obj, newly_linked_info.get('media_thumbnail_path')),
        media_title=newly_linked_info.get('media_title')
    )


@router.put("/media_links/{link_id}", response_model=ProductImageLinkResponse,
            dependencies=[Depends(require_module_write("products"))])
async def update_product_media_link_api(
    link_id: int,
    request_obj: Request,
    update_request: ProductImageLinkUpdateRequest,
    current_user: UserInDB = Depends(get_current_active_user)
):
    if update_request.display_order is None and update_request.alt_text is None:
        raise HTTPException(status_code=400, detail="No update data provided (display_order or alt_text).")

    # Check if link exists
    existing_link = product_media_links_crud.get_media_link_by_link_id(link_id=link_id)
    if not existing_link:
        raise HTTPException(status_code=404, detail="Product media link not found.")

    success = product_media_links_crud.update_media_link(
        link_id=link_id,
        display_order=update_request.display_order,
        alt_text=update_request.alt_text
    )
    if not success:
        raise HTTPException(status_code=500, detail="Failed to update product media link.")

    # Fetch the updated link with joined MediaItem details
    # Again, a specific CRUD function get_detailed_media_link_by_id(link_id) would be best.
    # For now, use get_media_links_for_product with the product_id from existing_link
    product_id = existing_link['product_id']
    all_product_links = product_media_links_crud.get_media_links_for_product(product_id)
    updated_link_info = next((l for l in all_product_links if l['link_id'] == link_id), None)

    if not updated_link_info:
        raise HTTPException(status_code=500, detail="Link updated, but could not retrieve details for response.")

    return ProductImageLinkResponse(
        link_id=updated_link_info['link_id'],
        media_item_id=updated_link_info['media_item_id'],
        display_order=updated_link_info['display_order'],
        alt_text=updated_link_info['alt_text'],
        image_url=construct_media_url(request_obj, updated_link_info.get('media_filepath')),
        thumbnail_url=construct_media_url(request_obj, updated_link_info.get('media_thumbnail_path')),
        media_title=updated_link_info.get('media_title')
    )

@router.delete("/media_links/{link_id}", status_code=204,
               dependencies=[Depends(require_module_write("products"))])
async def unlink_media_from_product_api(
    link_id: int,
    current_user: UserInDB = Depends(get_current_active_user)
):
    existing_link = product_media_links_crud.get_media_link_by_link_id(link_id=link_id)
    if not existing_link:
        raise HTTPException(status_code=404, detail="Product media link not found.")

    success = product_media_links_crud.unlink_media_from_product(link_id=link_id)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to unlink media from product.")
    return # No content

@router.post("/{product_id}/media_links/reorder", response_model=List[ProductImageLinkResponse],
             dependencies=[Depends(require_module_write("products"))])
async def reorder_product_media_links_api(
    product_id: int,
    request_obj: Request,
    reorder_request: ReorderProductMediaLinksRequest,
    current_user: UserInDB = Depends(get_current_active_user)
):
    # Check if product exists
    db_product = products_crud.get_product_by_id(product_id=product_id)
    if not db_product:
        raise HTTPException(status_code=404, detail="Product not found")

    success = product_media_links_crud.update_product_media_display_orders(
        product_id=product_id,
        ordered_media_item_ids=reorder_request.ordered_media_item_ids
    )
    if not success:
        raise HTTPException(status_code=400, detail="Failed to reorder media links. Ensure all media IDs are valid and linked to the product.")

    # Return the new order
    updated_links_raw = product_media_links_crud.get_media_links_for_product(product_id)

    response_links = []
    for link_data in updated_links_raw:
        response_links.append(ProductImageLinkResponse(
            link_id=link_data['link_id'],
            media_item_id=link_data['media_item_id'],
            display_order=link_data['display_order'],
            alt_text=link_data['alt_text'],
            image_url=construct_media_url(request_obj, link_data.get('media_filepath')),
            thumbnail_url=construct_media_url(request_obj, link_data.get('media_thumbnail_path')),
            media_title=link_data.get('media_title')
        ))
    return response_links
