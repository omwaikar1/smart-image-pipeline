"""In-memory stand-ins for Firestore and Cloud Storage, so tests never touch GCP."""


class FakeSnapshot:
    def __init__(self, data):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeDocRef:
    def __init__(self, docs, doc_id):
        self._docs, self._id = docs, doc_id

    def get(self):
        return FakeSnapshot(self._docs.get(self._id))

    def set(self, fields, merge=False):
        if merge and self._id in self._docs:
            self._docs[self._id].update(fields)
        else:
            self._docs[self._id] = dict(fields)


class FakeDB:
    def __init__(self, docs=None):
        self.docs = docs if docs is not None else {}

    def collection(self, name):
        assert name == "images"
        return type("Coll", (), {"document": lambda _s, doc_id: FakeDocRef(self.docs, doc_id)})()


class FakeBlob:
    def __init__(self, files, bucket_name, name):
        self._files, self._key = files, (bucket_name, name)

    def reload(self):
        if self._key not in self._files:
            raise FileNotFoundError(f"gs://{self._key[0]}/{self._key[1]}")
        self.size = len(self._files[self._key])
        self.generation = hash(self._files[self._key])  # changes whenever the content changes

    def download_as_bytes(self, if_generation_match=None, start=None, end=None):
        if self._key not in self._files:
            raise FileNotFoundError(f"gs://{self._key[0]}/{self._key[1]}")
        data = self._files[self._key]
        if if_generation_match is not None and if_generation_match != hash(data):
            raise RuntimeError("412 precondition failed: file changed since it was checked")
        if start is not None or end is not None:  # like GCS, `end` is inclusive
            data = data[start or 0 : None if end is None else end + 1]
        return data

    def upload_from_string(self, data, content_type=None):
        self._files[self._key] = data
        self.content_type = content_type


class FakeBucket:
    def __init__(self, files, name):
        self._files, self._name = files, name

    def blob(self, object_name):
        return FakeBlob(self._files, self._name, object_name)


class FakeStorage:
    """`files` maps (bucket, object name) -> bytes. Tests read it to see what was saved."""

    def __init__(self, files=None):
        self.files = files if files is not None else {}

    def bucket(self, name):
        return FakeBucket(self.files, name)
