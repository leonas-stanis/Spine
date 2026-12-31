from __future__ import annotations

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from config import STATIC_DIR
from progress import get_job
from views_backlog import (
    backlog,
    backlog_add_from_library,
    backlog_add_from_library_post,
    backlog_check_hltb,
    backlog_create,
    backlog_delete,
    backlog_edit,
    backlog_new,
    backlog_update,
    completed,
    completed_add_from_library,
    completed_add_from_library_post,
    completed_create,
    completed_delete,
    completed_edit,
    completed_new,
    completed_update,
    delete_game_from_database,
    update_game_field,
)
from views_bulk import bulk_action
from views_cart import (
    cart,
    cart_bundle,
    cart_bundle_create,
    cart_checkout,
    cart_create,
    cart_delete,
    cart_edit,
    cart_new,
    cart_queue,
    cart_queue_create,
    cart_update,
    update_cart_budget,
    update_cart_field,
)
from views_games import (
    game_cover,
    game_cover_save,
    game_detail,
    game_details_update,
    game_grids,
    game_hltb,
    game_igdb_cover,
    game_igdb_cover_save,
    game_note_update,
    game_sgdb_games,
)
from views_libraries import (
    libraries,
    libraries_add_title,
    libraries_add_title_post,
    libraries_create,
    libraries_delete,
    libraries_edit,
    libraries_new,
    libraries_update,
    update_library_field,
)
from views_purchases import (
    purchases,
    purchases_create,
    purchases_delete,
    purchases_edit,
    purchases_new,
    purchases_update,
    update_purchase_field,
    update_purchase_statistics,
)
from views_wishlists import (
    wishlist_add_titles,
    wishlist_add_titles_post,
    wishlist_cover,
    wishlist_cover_save,
    wishlist_grids,
    wishlist_igdb_cover,
    wishlist_igdb_cover_save,
    wishlist_sgdb_games,
    wishlists,
    wishlists_check_steam,
    wishlists_check_waitlist,
    wishlists_create,
    wishlists_delete,
    wishlists_edit,
    wishlist_detail,
    wishlists_move_to_cart,
    wishlists_move_to_waitlist,
    wishlists_new,
    wishlists_refresh_prices,
    wishlists_sync_steam,
    wishlists_update,
)


def root(_request: Request):
    return RedirectResponse("/backlog", status_code=307)


def service_worker(_request: Request):
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


async def job_status(request: Request):
    job = get_job(request.path_params["job_id"])
    if not job:
        raise HTTPException(status_code=404)
    return JSONResponse(job)


routes = [
    Route("/sw.js", service_worker),
    Route("/jobs/{job_id}", job_status),
    Route("/", root),
    Route("/backlog", backlog),
    Route("/backlog/new", backlog_new),
    Route("/backlog/new", backlog_create, methods=["POST"]),
    Route("/backlog/add-from-library", backlog_add_from_library),
    Route("/backlog/add-from-library", backlog_add_from_library_post, methods=["POST"]),
    Route("/backlog/check-hltb", backlog_check_hltb, methods=["POST"]),
    Route("/backlog/{game_id:int}/edit", backlog_edit),
    Route("/backlog/{game_id:int}/edit", backlog_update, methods=["POST"]),
    Route("/backlog/{game_id:int}/delete", backlog_delete, methods=["POST"]),
    Route("/completed", completed),
    Route("/completed/new", completed_new),
    Route("/completed/new", completed_create, methods=["POST"]),
    Route("/completed/add-from-library", completed_add_from_library),
    Route("/completed/add-from-library", completed_add_from_library_post, methods=["POST"]),
    Route("/completed/{game_id:int}/edit", completed_edit),
    Route("/completed/{game_id:int}/edit", completed_update, methods=["POST"]),
    Route("/completed/{game_id:int}/delete", completed_delete, methods=["POST"]),
    Route("/games/{game_id:int}", game_detail),
    Route("/games/{game_id:int}/hltb", game_hltb),
    Route("/games/{game_id:int}/cover", game_cover),
    Route("/games/{game_id:int}/cover", game_cover_save, methods=["POST"]),
    Route("/games/{game_id:int}/grids", game_grids),
    Route("/games/{game_id:int}/sgdb-games", game_sgdb_games),
    Route("/games/{game_id:int}/igdb-cover", game_igdb_cover),
    Route("/games/{game_id:int}/igdb-cover", game_igdb_cover_save, methods=["POST"]),
    Route("/bulk", bulk_action, methods=["POST"]),
    Route("/games/{game_id:int}/details", game_details_update, methods=["POST"]),
    Route("/games/{game_id:int}/note", game_note_update, methods=["POST"]),
    Route("/games/{game_id:int}/field", update_game_field, methods=["POST"]),
    Route("/games/{game_id:int}/delete", delete_game_from_database, methods=["POST"]),
    Route("/libraries", libraries),
    Route("/libraries/new", libraries_new),
    Route("/libraries/new", libraries_create, methods=["POST"]),
    Route("/libraries/add-title", libraries_add_title),
    Route("/libraries/add-title", libraries_add_title_post, methods=["POST"]),
    Route("/libraries/{item_id:int}/field", update_library_field, methods=["POST"]),
    Route("/libraries/{item_id:int}/edit", libraries_edit),
    Route("/libraries/{item_id:int}/edit", libraries_update, methods=["POST"]),
    Route("/libraries/{item_id:int}/delete", libraries_delete, methods=["POST"]),
    Route("/purchases", purchases),
    Route("/purchases/new", purchases_new),
    Route("/purchases/new", purchases_create, methods=["POST"]),
    Route("/purchases/stats", update_purchase_statistics, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/field", update_purchase_field, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/edit", purchases_edit),
    Route("/purchases/{purchase_id:int}/edit", purchases_update, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/delete", purchases_delete, methods=["POST"]),
    Route("/wishlists", wishlists),
    Route("/wishlists/check-waitlist", wishlists_check_waitlist, methods=["POST"]),
    Route("/wishlists/check-steam", wishlists_check_steam, methods=["POST"]),
    Route("/wishlists/sync-steam", wishlists_sync_steam, methods=["POST"]),
    Route("/wishlists/refresh-prices", wishlists_refresh_prices, methods=["POST"]),
    Route("/wishlists/add-titles", wishlist_add_titles),
    Route("/wishlists/add-titles", wishlist_add_titles_post, methods=["POST"]),
    Route("/wishlists/new", wishlists_new),
    Route("/wishlists/new", wishlists_create, methods=["POST"]),
    Route("/wishlists/{wishlist_id:int}/cover", wishlist_cover),
    Route("/wishlists/{wishlist_id:int}/cover", wishlist_cover_save, methods=["POST"]),
    Route("/wishlists/{wishlist_id:int}/grids", wishlist_grids),
    Route("/wishlists/{wishlist_id:int}/sgdb-games", wishlist_sgdb_games),
    Route("/wishlists/{wishlist_id:int}/igdb-cover", wishlist_igdb_cover),
    Route("/wishlists/{wishlist_id:int}/igdb-cover", wishlist_igdb_cover_save, methods=["POST"]),
    Route("/wishlists/{item_id:int}", wishlist_detail),
    Route("/wishlists/{item_id:int}/edit", wishlists_edit),
    Route("/wishlists/{item_id:int}/edit", wishlists_update, methods=["POST"]),
    Route("/wishlists/{item_id:int}/move-to-cart", wishlists_move_to_cart, methods=["POST"]),
    Route("/wishlists/{item_id:int}/waitlist", wishlists_move_to_waitlist, methods=["POST"]),
    Route("/wishlists/{item_id:int}/delete", wishlists_delete, methods=["POST"]),
    Route("/cart", cart),
    Route("/cart/queue", cart_queue),
    Route("/cart/queue", cart_queue_create, methods=["POST"]),
    Route("/cart/bundle", cart_bundle),
    Route("/cart/bundle", cart_bundle_create, methods=["POST"]),
    Route("/cart/new", cart_new),
    Route("/cart/new", cart_create, methods=["POST"]),
    Route("/cart/budget", update_cart_budget, methods=["POST"]),
    Route("/cart/checkout", cart_checkout, methods=["POST"]),
    Route("/cart/{item_id:int}/field", update_cart_field, methods=["POST"]),
    Route("/cart/{item_id:int}/edit", cart_edit),
    Route("/cart/{item_id:int}/edit", cart_update, methods=["POST"]),
    Route("/cart/{item_id:int}/delete", cart_delete, methods=["POST"]),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(routes=routes)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
