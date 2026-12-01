"""Independent arithmetic model for the synthetic reading-shelf fixture."""
def uid(kind, number):
    return f"{kind}0000000-0000-4000-8000-{number:012d}"


def shelf(owner, root, node=1):
    base = 1080 * (owner - 1) + 15 * (root - 1)
    return {
        "id": uid(2, base + node), "ownerId": uid(1, owner),
        "parentId": uid(2, base + node // 2) if node > 1 else None,
        "title": f"Shelf {owner}.{root}.{node}", "revision": 0,
    }


def detail(owner, root, node=1):
    cards = []
    for slot in range((root + node) % 5):
        post = 256 * (owner - 1) + 1 + ((29 * root + 7 * node + slot) % 256)
        cards.append({"id": uid(3, post), "content": f"Post {post}"})
    return {"shelf": shelf(owner, root, node), "cards": cards}


def tree(owner, root, node, depth, width):
    result = [detail(owner, root, node)]
    if depth and root <= 5:
        for child in range(node * 2, min(16, node * 2 + min(width, 2))):
            result.extend(tree(owner, root, child, depth - 1, width))
    return result
