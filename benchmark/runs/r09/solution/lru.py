class LRUCache:
    def __init__(self, capacity):
        self.capacity, self.data = capacity, {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, value):
        if len(self.data) >= self.capacity and key not in self.data:
            self.data.pop(next(iter(self.data)))
        self.data[key] = value
