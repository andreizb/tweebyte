"""Check the application methods entered during one native blocking qualification recording."""


def direct_role_entries(events, api, role, engine=None, scope="social"):
    prefix = {"entity-manager": "EntityManager", "hibernate-session": "Hibernate"}[api]
    if role == "tweet":
        access = prefix + "TweetAccess"
        allowed = {access, "OrmTweetStore", "OrmTweetRelations", "OrmIndexedCandidates", "PortableShelfStore", "ShelfStore"}
        if scope == "shelves":
            required = {
                access: {"find", "findForUpdate", "select", "reference", "persist", "flush", "update", "refresh"},
                "ShelfStore": {"one", "page", "catalog", "tree", "create", "rename", "append"},
            }
        else:
            required = {
                access: {"select", "nativeQuery", "persist"},
                "OrmTweetStore": {"findLockedByIdAndUserId", "findByHashtag"},
                "OrmTweetRelations": {"findByTextIn", "findRelationRowsByTweetIdIn"},
            }
            if engine == "postgresql":
                required["OrmTweetStore"].add("findBySimilarity")
            else:
                required["OrmIndexedCandidates"] = {"findCandidates"}
    elif role == "interaction":
        access = prefix + "InteractionAccess"
        allowed = {access, "OrmInteractionStore", "OrmFollowStore", "OrmLikeStore", "OrmReplyStore", "OrmRetweetStore"}
        if scope == "cleanup":
            required = {access: {"select", "find", "remove"}, "OrmFollowStore": {"findByStatus"},
                        "OrmInteractionStore": {"findAll", "deleteAll", "existsById"}}
        else:
            required = {access: {"select", "nativeQuery", "persist", "remove"},
                        "OrmFollowStore": {"countFollowersAndFollowing", "deleteByFollowerIdAndFollowedId"},
                        "OrmReplyStore": {"findInteractionsForTweets"}}
    else:
        raise ValueError(f"unknown direct ORM service {role}")
    entries = [event for event in events if event["layer"] in ("store", "repository")]
    calls = {}
    for entry in entries:
        name = entry["owner"].rsplit(".", 1)[-1]
        if entry["layer"] == "repository" or name not in allowed:
            raise ValueError(f"{api} {role} {scope} entered an unexpected persistence API: {entry['owner']}.{entry['method']}")
        calls.setdefault(name, set()).add(entry["method"])
    for name, needed in required.items():
        if missing := needed - calls.get(name, set()):
            raise ValueError(f"{api} {role} {scope} missing calls to {name}: {sorted(missing)}")
    return entries


def user_store_entries(events, api):
    prefix = {"entity-manager": "EntityManager", "hibernate-session": "Hibernate"}[api]
    required = {prefix + "UserStore": {"find"}, prefix + "MediaAssetStore": {"find", "select", "persist"}}
    allowed = {*required, "OrmUserStore", "OrmMediaAssetStore"}
    entries = [event for event in events if event["layer"] in ("store", "repository")]
    calls = {}
    for event in entries:
        owner = event["owner"].rsplit(".", 1)[-1]
        if event["layer"] == "repository" or owner not in allowed:
            raise ValueError(f"{api} user-service request entered an unexpected persistence API: {event['owner']}")
        calls.setdefault(owner, set()).add(event["method"])
    for owner, needed in required.items():
        if missing := needed - calls.get(owner, set()):
            raise ValueError(f"missing user-service calls to {owner}: {sorted(missing)}")
    return entries
