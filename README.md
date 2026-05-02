# Landslide India API

A read-only REST API for querying verified Indian landslide events collected weekly from regional and national news sources. Built with FastAPI, backed by MongoDB Atlas, and deployed on Render.

---

## Table of Contents

- [Overview](#overview)
- [Deployment](#deployment)
- [Authentication](#authentication)
- [Endpoints](#endpoints)
  - [Health](#health)
  - [Articles](#articles)
  - [Stats](#stats)
  - [Locations](#locations)
  - [Article-Locations](#article-locations)
- [Query Parameters](#query-parameters)
- [Response Shapes](#response-shapes)
- [Error Codes](#error-codes)
- [Local Development](#local-development)

---

## Overview

The pipeline behind this API runs every Monday at 02:00 UTC. It fetches Google News RSS for each Indian state in English and regional languages, verifies each article using an LLM, extracts structured location data (district, area, coordinates, landslide type, casualties, etc.), geocodes each location via Google Maps, and stores the results in MongoDB Atlas.

This API exposes that data over HTTP.

---

## Deployment

### Files required

```
api.py
requirements.txt
render.yaml
```

### Render (recommended — free tier)

1. Push all three files to a GitHub repository.
2. Go to [render.com](https://render.com) → **New → Blueprint** → connect your repo.
3. Render detects `render.yaml` automatically.
4. Before deploying, set these two environment variables manually in the Render dashboard (never commit them to git):

| Variable | Description |
|---|---|
| `MONGO_URI` | Your MongoDB Atlas connection string |
| `API_KEY` | A secret key for API authentication |

Generate a secure API key:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

5. Click **Apply** — the service will be live in 2–3 minutes.

### Environment variables (full list)

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | *(required)* | MongoDB Atlas connection string |
| `API_KEY` | *(required)* | Secret key for `X-API-Key` header auth |
| `DB_NAME` | `landslide_db` | MongoDB database name |
| `COLLECTION` | `articles` | MongoDB collection name |

---

## Authentication

All endpoints except `/` and `/health` require an API key passed as a request header:

```
X-API-Key: your-secret-key
```

Requests without a valid key receive a `401 Unauthorized` response.

**Example:**
```bash
curl https://your-api.onrender.com/articles \
  -H "X-API-Key: your-secret-key"
```

---

## Endpoints

### Health

#### `GET /`
Basic liveness check. No authentication required.

```bash
curl https://your-api.onrender.com/
```
```json
{"status": "ok", "message": "Landslide India API is running."}
```

---

#### `GET /health`
Checks database connectivity. Used by Render's uptime monitor. No authentication required.

```bash
curl https://your-api.onrender.com/health
```
```json
{"status": "ok", "db": "connected"}
```

---

### Articles

#### `GET /articles`
List verified landslide articles. All filters are optional and combinable.

```bash
curl "https://your-api.onrender.com/articles?state=Kerala&from_date=2024-07-01&limit=10" \
  -H "X-API-Key: your-secret-key"
```

| Parameter | Type | Description |
|---|---|---|
| `state` | string | Filter by Indian state name (case-insensitive) |
| `from_date` | YYYY-MM-DD | Start date inclusive |
| `to_date` | YYYY-MM-DD | End date inclusive |
| `landslide_type` | string | e.g. `debris flow`, `rockfall` |
| `district` | string | Filter by district name (case-insensitive) |
| `skip` | int | Pagination offset (default: 0) |
| `limit` | int | Results per page, max 100 (default: 20) |

---

#### `GET /articles/states`
Returns all distinct Indian states present in the database.

```bash
curl https://your-api.onrender.com/articles/states \
  -H "X-API-Key: your-secret-key"
```
```json
{"states": ["Assam", "Himachal Pradesh", "Kerala", "Manipur", ...]}
```

---

#### `GET /articles/{article_id}`
Fetch a single article by its MongoDB ObjectId.

```bash
curl https://your-api.onrender.com/articles/66a1f3c2e4b09d1234567890 \
  -H "X-API-Key: your-secret-key"
```

---

### Stats

#### `GET /stats`
High-level summary: total article count, breakdown by state, articles in the last 30 days.

```bash
curl https://your-api.onrender.com/stats \
  -H "X-API-Key: your-secret-key"
```
```json
{
  "total_articles": 843,
  "articles_last_30_days": 61,
  "by_state": [
    {"state": "Kerala", "count": 214},
    {"state": "Himachal Pradesh", "count": 187},
    ...
  ]
}
```

---

### Locations

#### `GET /locations`
Flat list of geocoded location points across all articles. One entry per geocoded location. Useful for map visualisations.

```bash
curl "https://your-api.onrender.com/locations?state=Uttarakhand&limit=50" \
  -H "X-API-Key: your-secret-key"
```

| Parameter | Type | Description |
|---|---|---|
| `state` | string | Filter by state (case-insensitive) |
| `from_date` | YYYY-MM-DD | Start date inclusive |
| `to_date` | YYYY-MM-DD | End date inclusive |
| `skip` | int | Pagination offset (default: 0) |
| `limit` | int | Results per page, max 500 (default: 100) |

---

### Article-Locations

The primary endpoint for location-centric queries. Unlike `/articles` which returns one record per article (with a nested `locations` array), these endpoints explode each location into its own flat record alongside the parent article's metadata.

A single article reporting three landslide locations produces three records here.

---

#### `GET /article-locations`
List location records across all articles. All filters are optional and combinable.

```bash
curl "https://your-api.onrender.com/article-locations?district=Wayanad&landslide_type=debris+flow" \
  -H "X-API-Key: your-secret-key"
```

| Parameter | Type | Description |
|---|---|---|
| `state` | string | Filter by state (case-insensitive) |
| `district` | string | Filter by district name (case-insensitive) |
| `area` | string | Matches `area_name` or `village_town_name` (case-insensitive) |
| `landslide_type` | string | e.g. `debris flow`, `rockfall`, `mudslide` |
| `triggering_factor` | string | e.g. `rainfall`, `earthquake` |
| `geocoded_only` | bool | Only return locations with valid lat/lon. Default: `true` |
| `from_date` | YYYY-MM-DD | Start date inclusive |
| `to_date` | YYYY-MM-DD | End date inclusive |
| `skip` | int | Pagination offset (default: 0) |
| `limit` | int | Results per page, max 200 (default: 20) |

---

#### `GET /article-locations/{article_id}`
All location records for a single article, each as a flat record with full article context attached.

```bash
curl https://your-api.onrender.com/article-locations/66a1f3c2e4b09d1234567890 \
  -H "X-API-Key: your-secret-key"
```
```json
{
  "article_id": "66a1f3c2e4b09d1234567890",
  "location_count": 2,
  "locations": [...]
}
```

---

## Response Shapes

### Article object
```json
{
  "id": "66a1f3c2e4b09d1234567890",
  "title": "Landslide blocks NH-44 in Manipur",
  "link": "https://...",
  "published": "Mon, 29 Jul 2024 08:30:00 GMT",
  "state": "Manipur",
  "date": "2024-07-29T00:00:00+00:00",
  "verification_status": "yes",
  "images": ["data/images/2024-07-29/0/hero.jpg"],
  "landslide_record": {
    "source_name": "The Hindu",
    "locations": [
      {
        "district_name": "Senapati",
        "area_name": "Mao",
        "road_name": "NH-44",
        "landslide_type": "debris flow",
        "triggering_factor": "rainfall",
        "casualty_description": "no casualties reported",
        "infrastructural_damage": "highway blocked",
        "landslide_size": "large",
        "date": "29/07/2024",
        "time": "06:00",
        "lat": 25.38,
        "lon": 94.01,
        "address_used": "Mao, Senapati, Manipur, India",
        "geocode_status": "ok"
      }
    ]
  }
}
```

### Article-location record (flat)
```json
{
  "article_id": "66a1f3c2e4b09d1234567890",
  "title": "Landslide blocks NH-44 in Manipur",
  "link": "https://...",
  "published": "Mon, 29 Jul 2024 08:30:00 GMT",
  "images": ["data/images/2024-07-29/0/hero.jpg"],
  "article_date": "2024-07-29T00:00:00+00:00",
  "article_state": "Manipur",
  "source_name": "The Hindu",
  "district_name": "Senapati",
  "area_name": "Mao",
  "road_name": "NH-44",
  "village_town": "",
  "village_town_name": "",
  "nearby": "",
  "landslide_type": "debris flow",
  "triggering_factor": "rainfall",
  "casualty_description": "no casualties reported",
  "infrastructural_damage": "highway blocked",
  "landslide_size": "large",
  "location_date": "29/07/2024",
  "location_time": "06:00",
  "lat": 25.38,
  "lon": 94.01,
  "address_used": "Mao, Senapati, Manipur, India",
  "geocode_status": "ok"
}
```

### Paginated list response
```json
{
  "total": 843,
  "skip": 0,
  "limit": 20,
  "results": [...]
}
```

---

## Error Codes

| Code | Meaning |
|---|---|
| `200` | Success |
| `401` | Missing or invalid `X-API-Key` header |
| `404` | Article not found |
| `422` | Invalid parameter (e.g. bad date format or ObjectId) |
| `500` | Server misconfiguration (e.g. `API_KEY` env var not set) |
| `503` | Database unreachable |

---

## Local Development

```bash
# Clone your repo
git clone https://github.com/your-username/your-repo.git
cd your-repo

# Create a virtual environment
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Set environment variables
export MONGO_URI="mongodb+srv://user:pass@cluster.mongodb.net/"
export API_KEY="dev-test-key"
export DB_NAME="landslide_db"
export COLLECTION="articles"

# Run the server
uvicorn api:app --reload
```

The API will be available at `http://localhost:8000`.  
Interactive docs (Swagger UI) at `http://localhost:8000/docs`.  
Alternative docs (ReDoc) at `http://localhost:8000/redoc`.

---

## Notes

- The Render free tier spins down after 15 minutes of inactivity. The next request cold-starts the service in ~30–50 seconds. To keep it warm, set up a cron pinger (e.g. [cron-job.org](https://cron-job.org)) hitting `/health` every 10 minutes.
- All date filters operate on the article's `date` field, which is stored as a BSON `ISODate` in MongoDB. The `location_date` field inside each location record is a raw `DD/MM/YYYY` string extracted from the article text and is not used for filtering.
- The `/article-locations` endpoint with `geocoded_only=true` (default) skips locations where geocoding failed or returned `lat=0, lon=0`. Set `geocoded_only=false` to include all extracted locations regardless of geocoding outcome.