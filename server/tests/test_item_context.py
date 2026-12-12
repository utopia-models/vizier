"""GET /queue/item-context: Domain > System > Components of a queue item come from the catalog, the mapping from item_context.json."""
import pytest
from test_queue import put, run, script, vz  # noqa: F401  (vz is the fixture)


def test_universe_item_maps_to_its_system(vz, tmp_path, monkeypatch):
    v, _ = vz
    cat = tmp_path / "cat"; (cat / "u").mkdir(parents=True)
    (cat / "u" / "x.yaml").write_text("""kind: System
metadata: {name: universe-videos, title: Universe videos}
spec: {domain: universe}
---
kind: Domain
metadata: {name: universe, title: Universe}
spec: {}
---
kind: Component
metadata: {name: daily-take, annotations: {utopia.models/source-path: eagle/content/content.py, utopia.models/kit: 'k1, k2'}}
spec: {type: service, system: universe-videos}
""")
    import item_context
    monkeypatch.setattr(item_context, "CATALOG", cat)
    async def f(c):
        await put(c, [{"id": "universe:a", "title": "A", "text": script(1), "meta": {"touch": "universe", "script_version": 2}},
                      {"id": "other", "title": "B", "text": script(2), "meta": {}}])
        j = await (await c.get("/queue/item-context?id=universe:a")).json()
        assert j["domain"]["title"] == "Universe" and j["system"]["name"] == "universe-videos" and j["script_version"] == 2
        assert j["components"][0]["tool"] == "eagle/content/content.py" and j["components"][0]["kit"] == ["k1", "k2"]
        assert j["words"] == 5 and j["seconds"] == 2
        assert "no catalog System" in (await (await c.get("/queue/item-context?id=other")).json())["error"]
        assert (await c.get("/queue/item-context?id=zzz")).status == 404
    run(v, f)
