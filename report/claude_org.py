"""Read aggregate Eksplane counts within the key's Claude organization."""
import datetime as dt
import os

ENDPOINT = "https://api.anthropic.com/v1/organizations/analytics/plugins"
PLUGINS = ("eksplane", "eksplane-local")
METRICS = ("install_count", "invocation_count", "distinct_user_count")


def fetch_day(client, day, key):
    # No user grouping. Filter before retrieval and retain only the three counts.
    params = {"date": day.isoformat(), "filter[]": ["plugin_name:" + name for name in PLUGINS]}
    headers = {"anthropic-version": "2026-10-21", "authorization": "Bearer " + key}
    counts, cursors = {}, set()
    while True:
        response = client.get(ENDPOINT, params=params, headers=headers, follow_redirects=False)
        if response.status_code == 400:
            # A new day can take a day or more to appear. Keep the prior day usable.
            return {"status": "date request rejected (400)", "plugins": {}}
        if response.status_code != 200:
            raise RuntimeError(f"Claude organization analytics returned HTTP {response.status_code}")
        body = response.json()
        for row in body["data"]:
            name = row["plugin_name"].lower()
            if name not in PLUGINS:
                continue
            if name in counts or any(row.get(k) is not None for k in ("user_id", "rbac_group_id", "product")):
                raise ValueError("Expected one ungrouped record per plugin")
            metrics = {k: row.get(k) for k in METRICS}
            if any(v is not None and (type(v) is not int or v < 0) for v in metrics.values()):
                raise ValueError("Invalid organization metric")
            counts[name] = metrics
        cursor = body.get("next_page")
        if not cursor:
            break
        if cursor in cursors:
            raise ValueError("Repeated Claude pagination cursor")
        cursors.add(cursor)
        params["page"] = cursor
    return {"status": "reported" if counts else "no named plugin rows", "plugins": counts}


def collect(client, day):
    key = os.environ["ANTHROPIC_ANALYTICS_KEY"]
    return {d.isoformat(): fetch_day(client, d, key) for d in (day, day - dt.timedelta(days=1))}


def probe(client):
    """Check access without logging headers or any returned account data."""
    day = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=3)
    if key := os.environ.get("ANTHROPIC_ANALYTICS_KEY"):
        result = fetch_day(client, day, key)
        if result["status"].startswith("date request rejected"):
            raise RuntimeError("Claude analytics rejected the requested date")
        print("Claude organization API authenticated successfully")
        return
    response = client.get(ENDPOINT, headers={"anthropic-version": "2026-10-21"},
                          params={"date": day.isoformat(),
                                  "filter[]": "plugin_name:eksplane"}, follow_redirects=False)
    print(f"Claude organization API without a key returned HTTP {response.status_code}")
    if response.status_code != 401:
        raise RuntimeError("Unexpected unauthenticated analytics response")
