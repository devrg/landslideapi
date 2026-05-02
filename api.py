"""
Landslide Pipeline — FastAPI Web API
Connects to MongoDB Atlas and exposes landslide data endpoints.
Deploy on Render (free tier).
"""

from fastapi import FastAPI, HTTPException, Query, Security, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure
from bson import ObjectId
from bson.errors import InvalidId
from datetime import datetime, timezone
from typing import Optional
import os, secrets

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Landslide India API",
    description="Query verified Indian landslide events collected weekly from news sources.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*", "X-API-Key"],
)

# ---------------------------------------------------------------------------
# API key authentication
# ---------------------------------------------------------------------------
# Set API_KEY in your Render environment variables.
# Callers must pass it as:  X-API-Key: <your-key>
# / and /health are intentionally left open for Render's uptime checks.

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(key: Optional[str] = Security(_api_key_header)):
    expected = os.environ.get("API_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=500,
            detail="API_KEY environment variable is not configured on the server."
        )
    if not key or not secrets.compare_digest(key, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API key. Pass it as the X-API-Key request header."
        )


# ---------------------------------------------------------------------------
# MongoDB connection (lazy singleton)
# ---------------------------------------------------------------------------

_client: Optional[MongoClient] = None


def get_collection():
    global _client
    if _client is None:
        uri = os.environ.get("MONGO_URI")
        if not uri:
            raise RuntimeError("MONGO_URI environment variable is not set.")
        _client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    db_name = os.environ.get("DB_NAME", "landslide_db")
    collection_name = os.environ.get("COLLECTION", "articles")
    return _client[db_name][collection_name]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ARTICLE_FIELDS = {
    "_id": 1,
    "title": 1,
    "link": 1,
    "published": 1,
    "state": 1,
    "date": 1,
    "verification_status": 1,
    "images": 1,
    "landslide_record": 1,
}


def serialize(doc: dict) -> dict:
    """Convert MongoDB document to JSON-serialisable dict."""
    doc["id"] = str(doc.pop("_id"))
    if isinstance(doc.get("date"), datetime):
        doc["date"] = doc["date"].isoformat()
    return doc


def paginate(query: dict, collection, skip: int, limit: int, sort_field="date"):
    total = collection.count_documents(query)
    cursor = (
        collection.find(query, ARTICLE_FIELDS)
        .sort(sort_field, -1)
        .skip(skip)
        .limit(limit)
    )
    items = [serialize(doc) for doc in cursor]
    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "results": items,
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", tags=["health"])
def root():
    return {"status": "ok", "message": "Landslide India API is running."}


@app.get("/health", tags=["health"])
def health():
    try:
        col = get_collection()
        col.database.client.admin.command("ping")
        return {"status": "ok", "db": "connected"}
    except ConnectionFailure as e:
        raise HTTPException(status_code=503, detail=f"DB unreachable: {e}")


# ---------------------------------------------------------------------------
# /articles — list with optional filters
# ---------------------------------------------------------------------------


@app.get("/articles", tags=["articles"], dependencies=[Depends(require_api_key)])
def list_articles(
    state: Optional[str] = Query(None, description="Filter by Indian state name (case-insensitive)"),
    from_date: Optional[str] = Query(None, description="Start date inclusive, format YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="End date inclusive, format YYYY-MM-DD"),
    landslide_type: Optional[str] = Query(None, description="Filter by landslide type (debris flow, rockfall, etc.)"),
    district: Optional[str] = Query(None, description="Filter by district name (case-insensitive)"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    """
    List verified landslide articles.
    All filters are optional and combinable.
    """
    col = get_collection()
    query: dict = {"verification_status": "yes"}

    if state:
        query["state"] = {"$regex": state.strip(), "$options": "i"}

    if from_date or to_date:
        date_filter: dict = {}
        try:
            if from_date:
                date_filter["$gte"] = datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if to_date:
                date_filter["$lte"] = datetime.strptime(to_date, "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, tzinfo=timezone.utc
                )
        except ValueError:
            raise HTTPException(status_code=422, detail="Dates must be in YYYY-MM-DD format.")
        query["date"] = date_filter

    if landslide_type:
        query["landslide_record.locations.landslide_type"] = {
            "$regex": landslide_type.strip(),
            "$options": "i",
        }

    if district:
        query["landslide_record.locations.district_name"] = {
            "$regex": district.strip(),
            "$options": "i",
        }

    return paginate(query, col, skip, limit)


# ---------------------------------------------------------------------------
# /articles/states — distinct state list
# ---------------------------------------------------------------------------


@app.get("/articles/states", tags=["articles"], dependencies=[Depends(require_api_key)])
def list_states():
    """Return all distinct Indian states present in the database."""
    col = get_collection()
    states = col.distinct("state", {"verification_status": "yes"})
    return {"states": sorted(s for s in states if s)}


# ---------------------------------------------------------------------------
# /articles/{article_id} — single article by MongoDB ObjectId
# ---------------------------------------------------------------------------


@app.get("/articles/{article_id}", tags=["articles"], dependencies=[Depends(require_api_key)])
def get_article(article_id: str):
    """Fetch a single article by its MongoDB ObjectId."""
    try:
        oid = ObjectId(article_id)
    except InvalidId:
        raise HTTPException(status_code=422, detail="Invalid article ID format.")

    col = get_collection()
    doc = col.find_one({"_id": oid}, ARTICLE_FIELDS)
    if not doc:
        raise HTTPException(status_code=404, detail="Article not found.")
    return serialize(doc)


# ---------------------------------------------------------------------------
# /stats — summary counts
# ---------------------------------------------------------------------------


@app.get("/stats", tags=["stats"], dependencies=[Depends(require_api_key)])
def stats():
    """High-level counts: total articles, breakdown by state, recent activity."""
    col = get_collection()
    total = col.count_documents({"verification_status": "yes"})

    pipeline = [
        {"$match": {"verification_status": "yes"}},
        {"$group": {"_id": "$state", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
    ]
    by_state = [
        {"state": r["_id"], "count": r["count"]}
        for r in col.aggregate(pipeline)
        if r["_id"]
    ]

    # Articles in last 30 days
    thirty_days_ago = datetime.now(tz=timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    from datetime import timedelta
    thirty_days_ago = thirty_days_ago - timedelta(days=30)
    recent = col.count_documents(
        {"verification_status": "yes", "date": {"$gte": thirty_days_ago}}
    )

    return {
        "total_articles": total,
        "articles_last_30_days": recent,
        "by_state": by_state,
    }


# ---------------------------------------------------------------------------
# /locations — flat list of geocoded locations for map usage
# ---------------------------------------------------------------------------


@app.get("/locations", tags=["locations"], dependencies=[Depends(require_api_key)])
def list_locations(
    state: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    """
    Returns a flat list of geocoded landslide location points,
    one entry per location record. Useful for map visualisations.
    """
    col = get_collection()
    query: dict = {
        "verification_status": "yes",
        "landslide_record.locations": {"$exists": True, "$ne": []},
    }

    if state:
        query["state"] = {"$regex": state.strip(), "$options": "i"}

    if from_date or to_date:
        date_filter: dict = {}
        try:
            if from_date:
                date_filter["$gte"] = datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if to_date:
                date_filter["$lte"] = datetime.strptime(to_date, "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, tzinfo=timezone.utc
                )
        except ValueError:
            raise HTTPException(status_code=422, detail="Dates must be in YYYY-MM-DD format.")
        query["date"] = date_filter

    pipeline = [
        {"$match": query},
        {"$unwind": "$landslide_record.locations"},
        {
            "$match": {
                "landslide_record.locations.geocode_status": "ok",
                "landslide_record.locations.lat": {"$ne": 0},
                "landslide_record.locations.lon": {"$ne": 0},
            }
        },
        {
            "$project": {
                "article_id": {"$toString": "$_id"},
                "title": 1,
                "link": 1,
                "state": 1,
                "date": 1,
                "loc": "$landslide_record.locations",
            }
        },
        {"$skip": skip},
        {"$limit": limit},
    ]

    results = []
    for doc in col.aggregate(pipeline):
        loc = doc.get("loc", {})
        results.append(
            {
                "article_id": doc.get("article_id"),
                "title": doc.get("title"),
                "link": doc.get("link"),
                "state": doc.get("state"),
                "date": doc["date"].isoformat() if isinstance(doc.get("date"), datetime) else doc.get("date"),
                "lat": loc.get("lat"),
                "lon": loc.get("lon"),
                "district": loc.get("district_name"),
                "area": loc.get("area_name"),
                "landslide_type": loc.get("landslide_type"),
                "casualties": loc.get("casualty_description"),
                "triggering_factor": loc.get("triggering_factor"),
                "address_used": loc.get("address_used"),
            }
        )

    return {"total_returned": len(results), "skip": skip, "limit": limit, "results": results}


# ---------------------------------------------------------------------------
# /article-locations — one record per location, with full article context
# ---------------------------------------------------------------------------


@app.get("/article-locations", tags=["article-locations"], dependencies=[Depends(require_api_key)])
def list_article_locations(
    state: Optional[str] = Query(None, description="Filter by state name (case-insensitive)"),
    district: Optional[str] = Query(None, description="Filter by district name (case-insensitive)"),
    area: Optional[str] = Query(None, description="Filter by area/village/town name (case-insensitive)"),
    landslide_type: Optional[str] = Query(None, description="Filter by landslide type (case-insensitive)"),
    triggering_factor: Optional[str] = Query(None, description="Filter by triggering factor e.g. rainfall (case-insensitive)"),
    geocoded_only: bool = Query(True, description="If true (default), only return locations with valid lat/lon"),
    from_date: Optional[str] = Query(None, description="Start date inclusive, format YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="End date inclusive, format YYYY-MM-DD"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=200),
):
    """
    Returns one record per landslide location, each enriched with its
    parent article's metadata (title, link, published date, images, source).

    A single article reporting multiple locations produces multiple records here —
    one per location. This is the primary endpoint for location-centric queries.
    """
    col = get_collection()

    # --- base article-level match ---
    article_match: dict = {"verification_status": "yes"}

    if state:
        article_match["state"] = {"$regex": state.strip(), "$options": "i"}

    if from_date or to_date:
        date_filter: dict = {}
        try:
            if from_date:
                date_filter["$gte"] = datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if to_date:
                date_filter["$lte"] = datetime.strptime(to_date, "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, tzinfo=timezone.utc
                )
        except ValueError:
            raise HTTPException(status_code=422, detail="Dates must be in YYYY-MM-DD format.")
        article_match["date"] = date_filter

    # --- location-level match (applied after $unwind) ---
    loc_match: dict = {}

    if geocoded_only:
        loc_match["location.geocode_status"] = "ok"
        loc_match["location.lat"] = {"$ne": 0}
        loc_match["location.lon"] = {"$ne": 0}

    if district:
        loc_match["location.district_name"] = {"$regex": district.strip(), "$options": "i"}

    if area:
        loc_match["$or"] = [
            {"location.area_name":         {"$regex": area.strip(), "$options": "i"}},
            {"location.village_town_name":  {"$regex": area.strip(), "$options": "i"}},
        ]

    if landslide_type:
        loc_match["location.landslide_type"] = {"$regex": landslide_type.strip(), "$options": "i"}

    if triggering_factor:
        loc_match["location.triggering_factor"] = {"$regex": triggering_factor.strip(), "$options": "i"}

    # --- count pipeline (for total) ---
    count_pipeline = [
        {"$match": article_match},
        {"$unwind": "$landslide_record.locations"},
        {"$replaceWith": {
            "$mergeObjects": [
                "$$ROOT",
                {"location": "$landslide_record.locations"},
            ]
        }},
        *([ {"$match": loc_match} ] if loc_match else []),
        {"$count": "total"},
    ]
    count_result = list(col.aggregate(count_pipeline))
    total = count_result[0]["total"] if count_result else 0

    # --- main pipeline ---
    pipeline = [
        {"$match": article_match},
        # Unwind locations so each array element becomes its own document
        {"$unwind": "$landslide_record.locations"},
        # Promote location fields to top level for clean filtering
        {"$replaceWith": {
            "$mergeObjects": [
                "$$ROOT",
                {"location": "$landslide_record.locations"},
            ]
        }},
        *([ {"$match": loc_match} ] if loc_match else []),
        # Shape the output: article context + one location block
        {"$project": {
            "_id": 0,
            "article_id":        {"$toString": "$_id"},
            "title":             1,
            "link":              1,
            "published":         1,
            "images":            1,
            "article_date":      "$date",
            "article_state":     "$state",
            "source_name":       "$landslide_record.source_name",
            # Full location block
            "nearby":            "$location.nearby",
            "road_name":         "$location.road_name",
            "village_town":      "$location.village_town",
            "village_town_name": "$location.village_town_name",
            "area_name":         "$location.area_name",
            "district_name":     "$location.district_name",
            "state_name":        "$location.state_name",
            "landslide_type":    "$location.landslide_type",
            "casualty_description": "$location.casualty_description",
            "landslide_size":    "$location.landslide_size",
            "triggering_factor": "$location.triggering_factor",
            "infrastructural_damage": "$location.infrastructural_damage",
            "location_date":     "$location.date",
            "location_time":     "$location.time",
            "lat":               "$location.lat",
            "lon":               "$location.lon",
            "address_used":      "$location.address_used",
            "geocode_status":    "$location.geocode_status",
        }},
        {"$sort": {"article_date": -1}},
        {"$skip": skip},
        {"$limit": limit},
    ]

    results = []
    for doc in col.aggregate(pipeline):
        if isinstance(doc.get("article_date"), datetime):
            doc["article_date"] = doc["article_date"].isoformat()
        results.append(doc)

    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "results": results,
    }


@app.get("/article-locations/{article_id}", tags=["article-locations"], dependencies=[Depends(require_api_key)])
def get_article_locations(article_id: str):
    """
    Return all location records for a single article by its MongoDB ObjectId.
    Each location in the article becomes a separate record in the response.
    """
    try:
        oid = ObjectId(article_id)
    except InvalidId:
        raise HTTPException(status_code=422, detail="Invalid article ID format.")

    col = get_collection()

    pipeline = [
        {"$match": {"_id": oid, "verification_status": "yes"}},
        {"$unwind": "$landslide_record.locations"},
        {"$replaceWith": {
            "$mergeObjects": [
                "$$ROOT",
                {"location": "$landslide_record.locations"},
            ]
        }},
        {"$project": {
            "_id": 0,
            "article_id":        {"$toString": "$_id"},
            "title":             1,
            "link":              1,
            "published":         1,
            "images":            1,
            "article_date":      "$date",
            "article_state":     "$state",
            "source_name":       "$landslide_record.source_name",
            "nearby":            "$location.nearby",
            "road_name":         "$location.road_name",
            "village_town":      "$location.village_town",
            "village_town_name": "$location.village_town_name",
            "area_name":         "$location.area_name",
            "district_name":     "$location.district_name",
            "state_name":        "$location.state_name",
            "landslide_type":    "$location.landslide_type",
            "casualty_description": "$location.casualty_description",
            "landslide_size":    "$location.landslide_size",
            "triggering_factor": "$location.triggering_factor",
            "infrastructural_damage": "$location.infrastructural_damage",
            "location_date":     "$location.date",
            "location_time":     "$location.time",
            "lat":               "$location.lat",
            "lon":               "$location.lon",
            "address_used":      "$location.address_used",
            "geocode_status":    "$location.geocode_status",
        }},
    ]

    results = []
    for doc in col.aggregate(pipeline):
        if isinstance(doc.get("article_date"), datetime):
            doc["article_date"] = doc["article_date"].isoformat()
        results.append(doc)

    if not results:
        raise HTTPException(status_code=404, detail="Article not found or has no locations.")

    return {
        "article_id": article_id,
        "location_count": len(results),
        "locations": results,
    }