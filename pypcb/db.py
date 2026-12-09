"""SQLite persistence: schema + migrations, project save/load, library index, backup/restore, JSON interchange."""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import Board, BoardLayer, Component, Footprint, Pad, Project, Track, Via

log = logging.getLogger("pypcb.db")
DB_NAME = "pypcb_studio.db"

MIGRATIONS: dict[int, str] = {
    1: """
CREATE TABLE schema_version(version INTEGER NOT NULL, applied_at TEXT NOT NULL);
CREATE TABLE projects(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE boards(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
  width_mm REAL NOT NULL, height_mm REAL NOT NULL, thickness_mm REAL NOT NULL, origin_x REAL NOT NULL, origin_y REAL NOT NULL, grid_mm REAL NOT NULL);
CREATE TABLE board_layers(id INTEGER PRIMARY KEY, board_id INTEGER NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, position INTEGER NOT NULL);
CREATE TABLE component_categories(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE footprints(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, category_id INTEGER REFERENCES component_categories(id),
  description TEXT NOT NULL DEFAULT '', ref_prefix TEXT NOT NULL DEFAULT 'U', source TEXT NOT NULL DEFAULT '',
  verified INTEGER NOT NULL DEFAULT 0, silk_json TEXT NOT NULL DEFAULT '[]', courtyard_json TEXT);
CREATE TABLE footprint_pads(id INTEGER PRIMARY KEY, footprint_id INTEGER NOT NULL REFERENCES footprints(id) ON DELETE CASCADE,
  number TEXT NOT NULL, pad_type TEXT NOT NULL, layer TEXT NOT NULL, drill_mm REAL NOT NULL DEFAULT 0);
CREATE TABLE pad_geometry(id INTEGER PRIMARY KEY, pad_id INTEGER NOT NULL UNIQUE REFERENCES footprint_pads(id) ON DELETE CASCADE,
  shape TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL, width REAL NOT NULL, height REAL NOT NULL, polygon_json TEXT);
CREATE TABLE components(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  ref TEXT NOT NULL, value TEXT NOT NULL DEFAULT '', footprint_id INTEGER NOT NULL REFERENCES footprints(id),
  x REAL NOT NULL, y REAL NOT NULL, rotation REAL NOT NULL, layer TEXT NOT NULL, position INTEGER NOT NULL,
  UNIQUE(project_id, ref));
CREATE TABLE component_properties(id INTEGER PRIMARY KEY, component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
  key TEXT NOT NULL, value TEXT NOT NULL, UNIQUE(component_id, key));
CREATE TABLE nets(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL, UNIQUE(project_id, name));
CREATE TABLE net_connections(id INTEGER PRIMARY KEY, net_id INTEGER NOT NULL REFERENCES nets(id) ON DELETE CASCADE,
  component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE, pad_number TEXT NOT NULL,
  UNIQUE(component_id, pad_number));
CREATE TABLE tracks(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  net_id INTEGER REFERENCES nets(id) ON DELETE SET NULL, layer TEXT NOT NULL, width_mm REAL NOT NULL,
  x1 REAL NOT NULL, y1 REAL NOT NULL, x2 REAL NOT NULL, y2 REAL NOT NULL);
CREATE TABLE vias(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  net_id INTEGER REFERENCES nets(id) ON DELETE SET NULL, x REAL NOT NULL, y REAL NOT NULL, drill_mm REAL NOT NULL, diameter_mm REAL NOT NULL);
CREATE TABLE copper_zones(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  net_id INTEGER REFERENCES nets(id) ON DELETE SET NULL, layer TEXT NOT NULL, polygon_json TEXT NOT NULL, clearance_mm REAL NOT NULL);
CREATE TABLE design_rules(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL, value_mm REAL NOT NULL, UNIQUE(project_id, name));
CREATE TABLE library_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE project_history(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE application_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX idx_components_project ON components(project_id);
CREATE INDEX idx_components_fp ON components(footprint_id);
CREATE INDEX idx_footprints_cat ON footprints(category_id);
CREATE INDEX idx_pads_fp ON footprint_pads(footprint_id);
CREATE INDEX idx_tracks_project ON tracks(project_id);
CREATE INDEX idx_netconn_net ON net_connections(net_id);
CREATE INDEX idx_history_project ON project_history(project_id);
""",
    2: """
ALTER TABLE footprint_pads ADD COLUMN label TEXT NOT NULL DEFAULT '';
""",
}
SCHEMA_VERSION = max(MIGRATIONS)


def data_dir() -> Path:
    d = Path(os.environ.get("PYPCB_HOME") or Path.home() / "PyPCB Studio")
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_db_path() -> Path:
    return data_dir() / DB_NAME


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations, each inside its own transaction. Returns the resulting schema version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for v in sorted(MIGRATIONS):
        if v > current:
            log.info("applying migration %d", v)
            try:
                conn.executescript(
                    f"BEGIN;{MIGRATIONS[v]}INSERT INTO schema_version VALUES({v},'{_now()}');PRAGMA user_version={v};COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
    return conn.execute("PRAGMA user_version").fetchone()[0]


# ---------------------------------------------------------------- footprints
def _category_id(conn, name: str) -> int:
    conn.execute("INSERT OR IGNORE INTO component_categories(name) VALUES(?)", (name,))
    return conn.execute("SELECT id FROM component_categories WHERE name=?", (name,)).fetchone()[0]


def upsert_footprint(conn, fp: Footprint) -> int:
    vals = (_category_id(conn, fp.category), fp.description, fp.ref_prefix, fp.source, int(fp.verified),
            json.dumps(fp.silkscreen), json.dumps(fp.courtyard))
    row = conn.execute("SELECT id FROM footprints WHERE name=?", (fp.name,)).fetchone()
    if row:
        fid = row[0]
        conn.execute("UPDATE footprints SET category_id=?,description=?,ref_prefix=?,source=?,verified=?,silk_json=?,"
                     "courtyard_json=? WHERE id=?", vals + (fid,))
        conn.execute("DELETE FROM footprint_pads WHERE footprint_id=?", (fid,))
    else:
        fid = conn.execute("INSERT INTO footprints(category_id,description,ref_prefix,source,verified,silk_json,"
                           "courtyard_json,name) VALUES(?,?,?,?,?,?,?,?)", vals + (fp.name,)).lastrowid
    for p in fp.pads:
        pid = conn.execute(
            "INSERT INTO footprint_pads(footprint_id,number,pad_type,layer,drill_mm,label) VALUES(?,?,?,?,?,?)",
            (fid, p.number, p.type, p.layer, p.drill, p.label),
        ).lastrowid
        conn.execute("INSERT INTO pad_geometry(pad_id,shape,x,y,width,height,polygon_json) VALUES(?,?,?,?,?,?,?)",
                     (pid, p.shape, p.x, p.y, p.width, p.height, json.dumps(p.polygon) if p.polygon else None))
    return fid


def load_footprint(conn, name: str) -> Footprint:
    r = conn.execute("SELECT f.*, c.name AS cat FROM footprints f LEFT JOIN component_categories c ON c.id=f.category_id "
                     "WHERE f.name=?", (name,)).fetchone()
    if r is None:
        raise KeyError(name)
    pads = [Pad(number=p["number"], label=p["label"], type=p["pad_type"], layer=p["layer"], drill=p["drill_mm"], shape=p["shape"],
                x=p["x"], y=p["y"], width=p["width"], height=p["height"],
                polygon=[tuple(pt) for pt in json.loads(p["polygon_json"])] if p["polygon_json"] else None)
            for p in conn.execute("SELECT fp.*, g.shape, g.x, g.y, g.width, g.height, g.polygon_json FROM footprint_pads fp "
                                  "JOIN pad_geometry g ON g.pad_id=fp.id WHERE fp.footprint_id=? ORDER BY fp.id", (r["id"],))]
    cy = json.loads(r["courtyard_json"]) if r["courtyard_json"] else None
    return Footprint(name=r["name"], category=r["cat"] or "Custom components", description=r["description"],
                     ref_prefix=r["ref_prefix"], pads=pads, silkscreen=[tuple(s) for s in json.loads(r["silk_json"])],
                     courtyard=tuple(cy) if cy else None, source=r["source"], verified=bool(r["verified"]))


def index_library(conn, footprints: dict[str, Footprint]) -> None:
    with conn:
        for fp in footprints.values():
            upsert_footprint(conn, fp)
        conn.execute("INSERT OR REPLACE INTO library_metadata VALUES('builtin_library_count',?)", (str(len(footprints)),))


def search_footprints(conn, text: str = "", category: str | None = None) -> list[tuple[str, str, bool, str]]:
    """Returns (name, category, verified, description)."""
    q = ("SELECT f.name, c.name, f.verified, f.description FROM footprints f LEFT JOIN component_categories c "
         "ON c.id=f.category_id WHERE (f.name LIKE ? OR f.description LIKE ?)")
    args: list = [f"%{text}%", f"%{text}%"]
    if category:
        q += " AND c.name=?"
        args.append(category)
    return [(r[0], r[1], bool(r[2]), r[3]) for r in conn.execute(q + " ORDER BY c.name, f.name", args)]


# ------------------------------------------------------------------ projects
def _save_wiring(conn: sqlite3.Connection, project_id: int, project: Project, component_ids: dict[str, int]) -> None:
    names = list(project.nets)
    for component in project.components:
        names.extend(component.pad_nets.values())
    names.extend(track.net for track in project.tracks if track.net)
    names.extend(via.net for via in project.vias if via.net)
    net_ids = {}
    for name in dict.fromkeys(names):
        cursor = conn.execute("INSERT INTO nets(project_id,name) VALUES(?,?)", (project_id, name))
        net_ids[name] = cursor.lastrowid
    for component in project.components:
        for pad, net in component.pad_nets.items():
            conn.execute(
                "INSERT INTO net_connections(net_id,component_id,pad_number) VALUES(?,?,?)",
                (net_ids[net], component_ids[component.ref], pad),
            )
    for track in project.tracks:
        conn.execute(
            "INSERT INTO tracks(project_id,net_id,layer,width_mm,x1,y1,x2,y2) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, net_ids.get(track.net), track.layer, track.width,
             track.x1, track.y1, track.x2, track.y2),
        )
    for via in project.vias:
        conn.execute(
            "INSERT INTO vias(project_id,net_id,x,y,drill_mm,diameter_mm) VALUES(?,?,?,?,?,?)",
            (project_id, net_ids.get(via.net), via.x, via.y, via.drill, via.diameter),
        )


def _load_wiring(conn: sqlite3.Connection, project_id: int) -> tuple[list[str], list[Track], list[Via]]:
    nets = [row[0] for row in conn.execute(
        "SELECT name FROM nets WHERE project_id=? ORDER BY id", (project_id,)
    )]
    tracks = [
        Track(net=row["net"], layer=row["layer"], width=row["width_mm"],
              x1=row["x1"], y1=row["y1"], x2=row["x2"], y2=row["y2"])
        for row in conn.execute(
            "SELECT t.*, n.name AS net FROM tracks t LEFT JOIN nets n ON n.id=t.net_id "
            "WHERE t.project_id=? ORDER BY t.id", (project_id,)
        )
    ]
    vias = [
        Via(net=row["net"], x=row["x"], y=row["y"], drill=row["drill_mm"], diameter=row["diameter_mm"])
        for row in conn.execute(
            "SELECT v.*, n.name AS net FROM vias v LEFT JOIN nets n ON n.id=v.net_id "
            "WHERE v.project_id=? ORDER BY v.id", (project_id,)
        )
    ]
    return nets, tracks, vias


def save_project(conn, project: Project) -> int:
    """Atomically save (insert or replace) a project with all components and project-local footprints."""
    with conn:
        now = _now()
        row = conn.execute("SELECT id FROM projects WHERE name=?", (project.name,)).fetchone()
        if row:
            pid = row[0]
            conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (now, pid))
            conn.execute("DELETE FROM boards WHERE project_id=?", (pid,))
            conn.execute("DELETE FROM components WHERE project_id=?", (pid,))
            conn.execute("DELETE FROM design_rules WHERE project_id=?", (pid,))
            conn.execute("DELETE FROM tracks WHERE project_id=?", (pid,))
            conn.execute("DELETE FROM vias WHERE project_id=?", (pid,))
            conn.execute("DELETE FROM nets WHERE project_id=?", (pid,))
        else:
            pid = conn.execute("INSERT INTO projects(name,created_at,updated_at) VALUES(?,?,?)",
                               (project.name, now, now)).lastrowid
        b = project.board
        bid = conn.execute("INSERT INTO boards(project_id,width_mm,height_mm,thickness_mm,origin_x,origin_y,grid_mm) "
                           "VALUES(?,?,?,?,?,?,?)", (pid, b.width, b.height, b.thickness, *b.origin, b.grid)).lastrowid
        for i, layer in enumerate(b.layers):
            conn.execute("INSERT INTO board_layers(board_id,name,kind,position) VALUES(?,?,?,?)", (bid, layer.name, layer.kind, i))
        for k, v in project.rules.items():
            conn.execute("INSERT INTO design_rules(project_id,name,value_mm) VALUES(?,?,?)", (pid, k, v))
        fids = {name: upsert_footprint(conn, fp) for name, fp in project.footprints.items()}
        component_ids = {}
        for i, c in enumerate(project.components):
            cid = conn.execute("INSERT INTO components(project_id,ref,value,footprint_id,x,y,rotation,layer,position) "
                               "VALUES(?,?,?,?,?,?,?,?,?)", (pid, c.ref, c.value, fids[c.footprint], c.x, c.y, c.rotation, c.layer, i)).lastrowid
            for k, v in c.properties.items():
                conn.execute("INSERT INTO component_properties(component_id,key,value) VALUES(?,?,?)", (cid, k, v))
            component_ids[c.ref] = cid
        _save_wiring(conn, pid, project, component_ids)
        conn.execute("INSERT INTO project_history(project_id,ts,action,detail) VALUES(?,?,?,?)",
                     (pid, now, "save", f"{len(project.components)} components"))
    log.info("saved project %r (%d components)", project.name, len(project.components))
    return pid


def list_projects(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM projects ORDER BY updated_at DESC, id DESC")]


def delete_project(conn, name: str) -> None:
    with conn:
        conn.execute("DELETE FROM projects WHERE name=?", (name,))


def load_project(conn, name: str) -> Project:
    p = conn.execute("SELECT id FROM projects WHERE name=?", (name,)).fetchone()
    if p is None:
        raise KeyError(f"project {name!r} not found")
    pid = p[0]
    b = conn.execute("SELECT * FROM boards WHERE project_id=?", (pid,)).fetchone()
    layers = [BoardLayer(name=r["name"], kind=r["kind"])
              for r in conn.execute("SELECT * FROM board_layers WHERE board_id=? ORDER BY position", (b["id"],))]
    board = Board(width=b["width_mm"], height=b["height_mm"], thickness=b["thickness_mm"],
                  origin=(b["origin_x"], b["origin_y"]), grid=b["grid_mm"], layers=layers)
    comps, fps = [], {}
    for r in conn.execute("SELECT c.*, f.name AS fpname FROM components c JOIN footprints f ON f.id=c.footprint_id "
                          "WHERE c.project_id=? ORDER BY c.position", (pid,)):
        props = {x["key"]: x["value"] for x in conn.execute("SELECT key,value FROM component_properties WHERE component_id=?", (r["id"],))}
        pad_nets = {row["pad_number"]: row["name"] for row in conn.execute(
            "SELECT nc.pad_number, n.name FROM net_connections nc JOIN nets n ON n.id=nc.net_id "
            "WHERE nc.component_id=?", (r["id"],)
        )}
        comps.append(Component(ref=r["ref"], value=r["value"], footprint=r["fpname"], x=r["x"], y=r["y"],
                               rotation=r["rotation"], layer=r["layer"], properties=props, pad_nets=pad_nets))
        if r["fpname"] not in fps:
            fps[r["fpname"]] = load_footprint(conn, r["fpname"])
    rules = {r["name"]: r["value_mm"] for r in conn.execute("SELECT name,value_mm FROM design_rules WHERE project_id=?", (pid,))}
    nets, tracks, vias = _load_wiring(conn, pid)
    return Project(name=name, board=board, components=comps, footprints=fps, rules=rules,
                   nets=nets, tracks=tracks, vias=vias)


# ----------------------------------------------------------- maintenance/IO
def integrity_check(conn) -> list[str]:
    problems = [r[0] for r in conn.execute("PRAGMA integrity_check") if r[0] != "ok"]
    problems += [f"FK violation in {r[0]} rowid {r[1]}" for r in conn.execute("PRAGMA foreign_key_check")]
    return problems


def backup_database(conn, dest: str | Path) -> None:
    dst = sqlite3.connect(str(dest))
    try:
        conn.backup(dst)
    finally:
        dst.close()


def restore_database(backup: str | Path, db_path: str | Path) -> None:
    """Validate then copy a backup over `db_path`. The caller must close any open connection first."""
    test = connect(backup)
    try:
        problems = integrity_check(test)
        if problems:
            raise ValueError(f"backup failed integrity check: {problems[:3]}")
    finally:
        test.close()
    shutil.copy2(backup, db_path)


def get_setting(conn, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM application_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_setting(conn, key: str, value: str) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO application_settings VALUES(?,?)", (key, value))


def export_json(project: Project, path: str | Path) -> None:
    Path(path).write_text(project.model_dump_json(indent=2), encoding="utf-8")


def import_json(path: str | Path) -> Project:
    return Project.model_validate_json(Path(path).read_text(encoding="utf-8"))
