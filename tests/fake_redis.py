"""Just enough of redis.asyncio, in memory, to test the economy offline."""

from fnmatch import fnmatchcase


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.published = []

    async def publish(self, channel, data):
        self.published.append((channel, data))

    async def ping(self):
        return True

    async def hincrby(self, key, field, amount):
        fields = self.data.setdefault(key, {})
        fields[field] = int(fields.get(field, 0)) + amount

    async def hdel(self, key, *fields):
        for field in fields:
            self.data.get(key, {}).pop(field, None)

    async def hincrbyfloat(self, key, field, amount):
        fields = self.data.setdefault(key, {})
        fields[field] = float(fields.get(field, 0)) + amount

    async def get(self, key):
        value = self.data.get(key)
        return None if value is None else str(value).encode()

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def setnx(self, key, value):
        if key in self.data:
            return False
        self.data[key] = value
        return True

    async def incrby(self, key, amount):
        self.data[key] = int(self.data.get(key, 0)) + amount

    async def incrbyfloat(self, key, amount):
        self.data[key] = float(self.data.get(key, 0)) + amount

    async def ttl(self, key):
        return -2  # no cooldowns in tests

    async def expire(self, key, seconds):
        pass

    async def exists(self, key):
        return key in self.data

    async def delete(self, key):
        return int(self.data.pop(key, None) is not None)

    async def getdel(self, key):
        return self.data.pop(key, None)

    async def hset(self, key, mapping):
        self.data.setdefault(key, {}).update(mapping)

    async def hgetall(self, key):
        return dict(self.data.get(key, {}))

    async def scan_iter(self, match="*"):
        for key in list(self.data):
            if fnmatchcase(key, match):
                yield key

    async def sadd(self, key, member):
        self.data.setdefault(key, set()).add(member)

    async def srem(self, key, member):
        self.data.get(key, set()).discard(member)

    async def smembers(self, key):
        return set(self.data.get(key, set()))

    async def sismember(self, key, member):
        return member in self.data.get(key, set())

    async def scard(self, key):
        return len(self.data.get(key, set()))

    async def zadd(self, key, mapping):
        self.data.setdefault(key, {}).update(mapping)

    async def zremrangebyscore(self, key, low, high):
        scores = self.data.get(key, {})
        for member in [m for m, score in scores.items() if low <= score <= high]:
            del scores[member]

    async def zrangebyscore(self, key, low, high):
        return [m for m, score in sorted(self.data.get(key, {}).items(), key=lambda item: item[1]) if low <= score <= high]

    async def zrem(self, key, member):
        self.data.get(key, {}).pop(member, None)

    async def lpush(self, key, value):
        self.data.setdefault(key, []).insert(0, value)

    async def lrange(self, key, start, stop):
        items = self.data.get(key, [])
        return items[start:] if stop == -1 else items[start:stop + 1]

    async def mget(self, keys):
        return [self.data.get(key) for key in keys]

    async def rpush(self, key, value):
        self.data.setdefault(key, []).append(value)

    async def ltrim(self, key, start, stop):
        if key in self.data:
            self.data[key] = self.data[key][start:] if stop == -1 else self.data[key][start:stop + 1]
