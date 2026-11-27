"""Clip metadata limits shared by the project API and the schedule."""


def validate(raw):
    if not isinstance(raw, dict):
        raise ValueError('Metadata must be an object.')
    meta = {}
    for name, limit in [('title', 100), ('caption', 300), ('description', 4000)]:
        value = raw.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f'{name} is required and must be at most {limit} characters.')
        meta[name] = value.strip()
    for name in ('tags', 'hashtags'):
        value = raw.get(name, [])
        if not isinstance(value, list) or len(value) > 15 or any(not isinstance(x, str) or len(x) > 60 for x in value):
            raise ValueError(f'{name} must contain at most 15 entries of 60 characters each.')
        meta[name] = [x.strip() for x in value if x.strip()]
    return meta
