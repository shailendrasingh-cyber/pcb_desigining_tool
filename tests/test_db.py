import sqlite3

import pytest

from pypcb import db
from pypcb.footprints import all_footprints
from pypcb.models import Board, Footprint, Pad, Project

LIB = all_footprints()
TABLES = {"projects", "boards", "components", "component_categories", "footprints", "footprint_pads", "pad_geometry",
          "nets", "net_connections", "tracks", "vias", "board_layers", "copper_zones", "design_rules",
          "component_properties", "library_metadata", "project_history", "application_settings"}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    db.migrate(c)
    yield c
    c.close()


def _project() -> Project:
    p = Project(name="Trainer", board=Board(width=160, height=110, grid=1.27))
    p.add_component(LIB["DIP-16"], 40.64, 30.48)
    c = p.add_component(LIB["R_0805"], 12.7, 7.62, "B.Cu")
    c.rotation, c.value, c.properties = 270.0, "10k", {"tolerance": "1%", "mpn": "x"}
    custom = Footprint(name="MyPoly", ref_prefix="X", verified=True, source="datasheet rev A", pads=[
        Pad(number="1", label="+", shape="polygon", x=0.3, y=-0.2, width=1, height=1, polygon=[(0, 0), (1, 0), (0.5, 0.9)]),
        Pad(number="MH", type="npth", shape="circle", x=3, y=3, width=2.2, height=2.2, drill=2.2, layer="*.Cu")],
        silkscreen=[(0, 0, 1, 1)])
    p.add_component(custom, 100.123456, 50.5)
    p.rules["min_clearance"] = 0.15
    return p


def test_schema(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.migrate(conn) == db.SCHEMA_VERSION  # idempotent
    assert db.integrity_check(conn) == []


def test_v1_database_migrates_pad_labels(tmp_path):
    c = db.connect(tmp_path / "v1.db")
    c.executescript(
        "BEGIN;" + db.MIGRATIONS[1] +
        "INSERT INTO schema_version VALUES(1,'legacy');PRAGMA user_version=1;COMMIT;"
    )
    assert db.migrate(c) == 2
    columns = {row["name"] for row in c.execute("PRAGMA table_info(footprint_pads)")}
    assert "label" in columns
    c.close()


def test_roundtrip_preserves_components_and_geometry(conn):
    p = _project()
    db.save_project(conn, p)
    q = db.load_project(conn, "Trainer")
    assert q.model_dump() == p.model_dump()


def test_resave_replaces_not_duplicates(conn):
    p = _project()
    db.save_project(conn, p)
    p.remove("R1")
    p.board.width = 99
    db.save_project(conn, p)
    q = db.load_project(conn, "Trainer")
    assert [c.ref for c in q.components] == ["U1", "X1"] and q.board.width == 99
    assert db.list_projects(conn) == ["Trainer"]
    assert conn.execute("SELECT COUNT(*) FROM boards").fetchone()[0] == 1


def test_foreign_keys_enforced_and_cascade(conn):
    pid = db.save_project(conn, _project())
    with pytest.raises(sqlite3.IntegrityError), conn:
        conn.execute("INSERT INTO components(project_id,ref,footprint_id,x,y,rotation,layer,position) VALUES(?,?,?,?,?,?,?,?)",
                     (pid, "Z1", 99999, 0, 0, 0, "F.Cu", 0))
    db.delete_project(conn, "Trainer")
    assert conn.execute("SELECT COUNT(*) FROM components").fetchone()[0] == 0


def test_failed_save_rolls_back(conn):
    p = _project()
    db.save_project(conn, p)
    p.components[0].footprint = "does-not-exist"
    with pytest.raises(KeyError):
        db.save_project(conn, p)
    assert len(db.load_project(conn, "Trainer").components) == 3


def test_backup_restore_and_search(conn, tmp_path):
    db.index_library(conn, LIB)
    db.save_project(conn, _project())
    db.backup_database(conn, tmp_path / "b.db")
    conn.close()
    db.restore_database(tmp_path / "b.db", tmp_path / "restored.db")
    c2 = db.connect(tmp_path / "restored.db")
    assert db.load_project(c2, "Trainer").components[1].value == "10k"
    assert [r[0] for r in db.search_footprints(c2, "dip")] == ["DIP-16", "DIP-8"]
    assert db.search_footprints(c2, "", "Resistors")[0][1] == "Resistors"
    c2.close()


def test_json_interchange(tmp_path):
    p = _project()
    db.export_json(p, tmp_path / "p.json")
    assert db.import_json(tmp_path / "p.json") == p
