RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status in RETRYABLE


def parse_tags(text, tags=None):
    if tags is None:
        tags = []
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "admin"


def slugify(words):
    slugs = []
    for word in words:
        slugs.append(word.strip().lower())
    return "-".join(slugs)
