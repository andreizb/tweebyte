"""Exercise the public Post REST contract against the launched native executable."""

import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def request(base, method, path, expected, data=None):
    payload = json.dumps(data).encode("utf-8") if data is not None else None
    message = Request(base + path, data=payload, method=method,
                      headers={"Content-Type": "application/json"})
    try:
        response = urlopen(message, timeout=4)
    except HTTPError as failure:
        response = failure
    with response:
        body = response.read()
        if response.status != expected:
            raise AssertionError(f"{method} {path} returned {response.status}, expected {expected}: {body!r}")
        return json.loads(body) if body else None


def main(port):
    base = f"http://127.0.0.1:{port}"
    posts = "/posts?author=fixture"
    for _ in range(30):
        try:
            assert request(base, "GET", posts, 200) == []
            break
        except URLError:
            time.sleep(1)
    else:
        raise RuntimeError("Native Quarkus listener did not start")

    created = request(base, "POST", "/posts", 201,
                      {"author": "fixture", "body": "first", "idempotencyKey": "unique"})
    row = f"/posts/{created['id']}"
    assert request(base, "GET", row, 200)["body"] == "first"
    request(base, "PUT", row, 403, {"author": "non-owner", "body": "denied"})
    edited = request(base, "PUT", row, 200, {"author": "fixture", "body": "updated"})
    assert edited["body"] == "updated"

    conflict = request(base, "POST", "/posts/rollback", 409, {
        "author": "fixture", "body": "new", "firstKey": "must-rollback", "existingKey": "unique",
    })
    assert conflict["error"] == "duplicate idempotency key"
    remaining = request(base, "GET", posts, 200)
    assert [post["idempotencyKey"] for post in remaining] == ["unique"]

    request(base, "DELETE", row + "?author=fixture", 204)
    request(base, "GET", row, 404)
    print("Quarkus Native Image and PostgreSQL passed bootstrap, ownership, CRUD, query and rollback")


if __name__ == "__main__":
    main(int(sys.argv[1]))
