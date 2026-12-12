"""Count four scheduled GETs on each read route using the pinned k6 container and a loopback HTTP fixture."""
import argparse
from collections import Counter
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from conditional_trial import write_json
from fixture import uuid_text
from read_samples import read_points, reconcile
from read_trial import bundle, generate_requests
from read_witness import FEED, PROFILE
from register import file_sha


class Recorder(BaseHTTPRequestHandler):
    def do_GET(self):
        key = (self.path, self.headers.get("Authorization", ""))
        self.server.received.append((self.headers.get("X-Request-ID", ""), *key))
        body = self.server.responses.get(key)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *_):
        pass


def check(prepared, workload, out):
    trial, keys = bundle(prepared)
    identity = trial["identity"]
    url = urlsplit(trial["gateway"])
    if (identity["phase"] != "functional" or identity["workload"] != workload or trial["offered"] != 4
            or url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.path):
        raise ValueError("the wire check requires a four-read functional bundle targeting a loopback HTTP port")
    out.mkdir(parents=True)
    references, routes, tokens = [], {}, {}
    with ThreadingHTTPServer((url.hostname, url.port), Recorder) as server:
        server.responses, server.received = {}, []
        for index, key in enumerate(keys):
            owner = key["owner"]
            author = owner if workload == PROFILE else key["peer"]
            tokens[owner] = f"fixture-owner-{index}"
            pages = []
            for page in range(trial["pages"]):
                posts = [{"id": uuid_text(3, 1 + 100 * index + page * trial["page_size"] + n),
                          "likes_count": 0, "replies_count": 0, "retweets_count": 0, "hashtags": [], "mentions": []}
                         for n in range(trial["page_size"])]
                pages.append(posts)
            reference = {"owner": owner, "author": author, "handle": key["handle"], "followers": 1, "following": 1, "pages": pages}
            references.append(reference)
            for page, posts in enumerate(pages):
                if workload == PROFILE:
                    path = f"/user-service/users/{owner}"
                    body = {"id": owner, "user_name": key["handle"], "followers": 1, "following": 1, "tweets": posts}
                else:
                    path = f"/tweet-service/tweets/{owner}/feed?page={page}&size={trial['page_size']}"
                    body = [dict(post, user_id=author) for post in posts]
                routes[index, page] = (path, "Bearer " + tokens[owner])
                server.responses[routes[index, page]] = body
        write_json(out / "tokens.json", tokens)
        write_json(out / "expected.json", references)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            code = generate_requests(prepared, out / "tokens.json", trial, out, network="host")
        finally:
            server.shutdown()
            thread.join()
    samples, drops = read_points(out / "generator/raw.json", trial)
    with (out / "attempts.csv").open("x", newline="") as ledger:
        observed, errors = reconcile(trial, keys, samples, drops, csv.writer(ledger))
    planned = [(f"{identity['physical_trial_id']}/{n}", *routes[n % len(keys), n // len(keys) % trial["pages"]])
               for n in range(trial["offered"])]
    if code or errors or Counter(server.received) != Counter(planned) or set(samples) != set(range(4)) or observed["reads"] != 4:
        raise ValueError(f"{workload}: expected four matching HTTP GETs and four reconciled attempts, "
                         f"received {len(server.received)} GETs, {observed['reads']} reads, exit {code}, errors {sorted(errors)}")
    return {"workload": workload, "offered": 4, "wire_gets": len(server.received), "reconciled_reads": observed["reads"],
            "ordinals": sorted(samples), "dropped": drops, "k6_image": trial["k6_image"], "script_sha256": trial["script_sha256"],
            "requests": [{"request_id": request_id, "path": path} for request_id, path, _ in server.received],
            "raw_sha256": file_sha(out / "generator/raw.json"), "attempts_sha256": file_sha(out / "attempts.csv")}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("profile", "feed", "out"):
        cli.add_argument("--" + arg, required=True, type=Path)
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    results = [check(path, workload, args.out / workload) for path, workload in ((args.profile, PROFILE), (args.feed, FEED))]
    write_json(args.out / "receipt.json", results)
    print(json.dumps(results))
