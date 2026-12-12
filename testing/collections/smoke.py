#!/usr/bin/env python3
"""Exercise a seeded, disposable Tweebyte collections API. Writes only a new test owner's shelves."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from oracle import detail, shelf, tree, uid


class Api:
    def __init__(self, url):
        self.url = url.rstrip("/") + "/collections"

    def call(self, method, path, body=None, status=200):
        payload = None if body is None else json.dumps(body).encode()
        req = Request(self.url + path, data=payload, method=method,
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urlopen(req, timeout=20) as response:
                actual, raw = response.status, response.read()
        except HTTPError as err:
            actual, raw = err.code, err.read()
        if actual != status:
            raise ValueError(f"{method} {path}: expected {status}, received {actual}")
        return json.loads(raw) if raw and actual < 400 else None


def equal(actual, expected):
    if actual != expected:
        raise ValueError(f"Content or ordering mismatch: {actual!r} vs {expected!r}")


def exercise(url, owners):
    api = Api(url)
    for number in sorted({1, owners}):
        owner = uid(1, number)
        base = f"/owners/{owner}"
        for root in (1, 4, 5):
            row = shelf(number, root)
            ident = row["id"]
            equal(api.call("GET", f"/shelves/{ident}"), row)
            for depth, width in ((0, 1), (3, 1), (2, 5)):
                equal(api.call("GET", f"/shelves/{ident}/tree?depth={depth}&width={width}"),
                      tree(number, root, 1, depth, width))
        for offset, limit in ((0, 1), (1, 3), (3, 32), (5, 64), (70, 12), (72, 6)):
            roots = range(offset + 1, min(offset + limit, 72) + 1)
            equal(api.call("GET", f"{base}/shelves?offset={offset}&limit={limit}"), [shelf(number,r) for r in roots])
            equal(api.call("GET", f"{base}/catalog?offset={offset}&limit={limit}"), [detail(number,r) for r in roots])
    api.call("GET", "/shelves/" + uid(2, 0), status=404)
    api.call("GET", f"/shelves/{uid(2,1)}/tree?depth=4", status=400)
    api.call("GET", f"/owners/{uid(1,1)}/shelves?limit=0", status=400)
    owner_path = "/owners/" + str(uuid4()) + "/shelves"
    new = api.call("POST", owner_path, {"title": "My reading"}, 201)
    ident = new["id"]
    target = owner_path + "/" + ident
    read = "/shelves/" + ident
    foreign = "/owners/" + str(uuid4()) + "/shelves"
    api.call("PUT", f"{foreign}/{ident}", {"title": "Wrong", "revision": 0}, 404)
    api.call("POST", foreign, {"title":"Wrong parent", "parentId":ident}, 404)
    child = api.call("POST", owner_path, {"title":"Nested", "parentId":ident}, 201)
    equal(api.call("GET", read + "/tree")[1]["shelf"], child)
    posts = [uid(3, 12), uid(3, 5)]
    saved = api.call("POST", target + "/cards", {"tweetIds": posts})
    equal(saved["revision"], 1)
    api.call("POST", target + "/cards", {"tweetIds": [uid(3,7), posts[0]]}, 409)
    api.call("POST", target + "/cards", {"tweetIds": [uid(3,8), uid(3,0)]}, 409)
    api.call("POST", target + "/cards", {"tweetIds": [posts[0],posts[0]]}, 409)
    api.call("POST", target + "/cards", {"tweetIds": []}, 400)
    def change(title):
        try:
            return api.call("PUT", target, {"title":title, "revision":1})["title"]
        except ValueError as error:
            if not str(error).endswith("received 409"):
                raise
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [title for title in pool.map(change, ("One","Two")) if title is not None]
    equal(len(winners), 1)
    final = api.call("GET", read + "/tree")[0]
    equal(final["shelf"]["revision"], 2)
    equal(final["shelf"]["title"], winners[0])
    equal(final["cards"], [{"id":posts[0],"content":"Post 12"},{"id":posts[1],"content":"Post 5"}])
    equal(api.call("GET", target.replace(owner_path, "/shelves")), final["shelf"])
    api.call("PUT", target, {"title":"Stale", "revision":0}, 409)
    return {"contract": "reading-shelves-v1", "ownersChecked": sorted({1, owners}),
            "status": "passed", "concurrentWinners": len(winners), "finalRevision": 2}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--owners", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(exercise(args.url, args.owners), sort_keys=True))
