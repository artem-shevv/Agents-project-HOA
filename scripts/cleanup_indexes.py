"""Remove only obsolete, rebuildable HOA index collections in this project's Qdrant."""

import re

from hoa.config import Settings
from hoa.search import Search
from hoa.store import Store

cfg = Settings()
search = Search(cfg, Store(cfg.db))
search.prepare()
removed = []
for collection in search.client.get_collections().collections:
    if collection.name != search.collection and re.fullmatch(r"hoa_[0-9a-f]{20}", collection.name):
        search.client.delete_collection(collection.name)
        removed.append(collection.name)
print("Obsolete rebuildable index collections removed:", len(removed))
print("Active collection retained:", search.collection)
search.client.close()
