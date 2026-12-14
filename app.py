import os, json, sqlite3, random
from flask import Flask, request, render_template, redirect, url_for, jsonify, send_from_directory

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "cuoti.db")
UPLOAD = os.path.join(BASE, "uploads")
os.makedirs(UPLOAD, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB

def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS questions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        stem TEXT NOT NULL,
        options TEXT,          -- JSON: ["A...","B...","C...","D..."]
        answer TEXT,           -- "A" / "B" ...
        analysis TEXT,         -- 解析
        knowledge TEXT,        -- 知识点标签, 逗号分隔
        confusion TEXT,        -- 易混淆点备注
        image TEXT,            -- 截图文件名(可选)
        correct_count INTEGER DEFAULT 0,
        wrong_count INTEGER DEFAULT 0,
        streak INTEGER DEFAULT 0,
        created_at TEXT DEFAULT (datetime('now','localtime'))
    );
    """)
    conn.commit()
    conn.close()

init_db()

@app.route("/")
def index():
    return render_template("index.html")

# ---------- API ----------
@app.route("/api/questions", methods=["GET"])
def api_list():
    kw = request.args.get("kw", "").strip()
    tag = request.args.get("tag", "").strip()
    conn = db()
    sql = "SELECT * FROM questions WHERE 1=1"
    args = []
    if kw:
        sql += " AND (stem LIKE ? OR knowledge LIKE ?)"
        args += [f"%{kw}%", f"%{kw}%"]
    if tag:
        sql += " AND knowledge LIKE ?"
        args.append(f"%{tag}%")
    sql += " ORDER BY id DESC"
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["options"] = json.loads(d["options"]) if d["options"] else []
        d["knowledge"] = [k for k in (d["knowledge"] or "").split(",") if k.strip()]
        out.append(d)
    return jsonify(out)

@app.route("/api/questions", methods=["POST"])
def api_add():
    data = request.get_json()
    conn = db()
    conn.execute("""
        INSERT INTO questions(stem, options, answer, analysis, knowledge, confusion, image)
        VALUES (?,?,?,?,?,?,?)
    """, (
        data.get("stem", ""),
        json.dumps(data.get("options", []), ensure_ascii=False),
        data.get("answer", ""),
        data.get("analysis", ""),
        ",".join(data.get("knowledge", [])) if isinstance(data.get("knowledge"), list) else data.get("knowledge", ""),
        data.get("confusion", ""),
        data.get("image", "")
    ))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/questions/<int:qid>", methods=["DELETE"])
def api_del(qid):
    conn = db()
    conn.execute("DELETE FROM questions WHERE id=?", (qid,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/questions/<int:qid>/grade", methods=["POST"])
def api_grade(qid):
    """判分: 记录对错, 更新连击"""
    data = request.get_json()
    correct = bool(data.get("correct"))
    conn = db()
    row = conn.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
    if not row:
        conn.close()
        return jsonify({"ok": False}), 404
    if correct:
        conn.execute("UPDATE questions SET correct_count=correct_count+1, streak=streak+1 WHERE id=?", (qid,))
    else:
        conn.execute("UPDATE questions SET wrong_count=wrong_count+1, streak=0 WHERE id=?", (qid,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/random", methods=["GET"])
def api_random():
    """随机抽题 (可指定知识点)"""
    tag = request.args.get("tag", "").strip()
    conn = db()
    sql = "SELECT * FROM questions"
    args = []
    if tag:
        sql += " WHERE knowledge LIKE ?"
        args.append(f"%{tag}%")
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    if not rows:
        return jsonify([])
    rows = [dict(r) for r in rows]
    random.shuffle(rows)
    for r in rows:
        r["options"] = json.loads(r["options"]) if r["options"] else []
        r["knowledge"] = [k for k in (r["knowledge"] or "").split(",") if k.strip()]
    return jsonify(rows[:10])

@app.route("/api/tags", methods=["GET"])
def api_tags():
    conn = db()
    rows = conn.execute("SELECT knowledge FROM questions WHERE knowledge IS NOT NULL AND knowledge != ''").fetchall()
    conn.close()
    tags = set()
    for r in rows:
        for k in (r["knowledge"] or "").split(","):
            if k.strip():
                tags.add(k.strip())
    return jsonify(sorted(tags))

@app.route("/api/stats", methods=["GET"])
def api_stats():
    conn = db()
    rows = conn.execute("SELECT * FROM questions").fetchall()
    conn.close()
    total = len(rows)
    mastered = sum(1 for r in rows if r["streak"] >= 3)
    by_tag = {}
    for r in rows:
        for k in (r["knowledge"] or "").split(","):
            k = k.strip()
            if not k: continue
            s = by_tag.setdefault(k, {"total": 0, "correct": 0, "wrong": 0, "mastered": 0})
            s["total"] += 1
            s["correct"] += r["correct_count"]
            s["wrong"] += r["wrong_count"]
            if r["streak"] >= 3: s["mastered"] += 1
    return jsonify({"total": total, "mastered": mastered, "by_tag": by_tag})

@app.route("/api/export", methods=["GET"])
def api_export():
    conn = db()
    rows = conn.execute("SELECT * FROM questions").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route("/api/import", methods=["POST"])
def api_import():
    data = request.get_json()
    if not isinstance(data, list):
        return jsonify({"ok": False, "msg": "格式不对"}), 400
    conn = db()
    for d in data:
        conn.execute("""
            INSERT INTO questions(stem, options, answer, analysis, knowledge, confusion, image)
            VALUES (?,?,?,?,?,?,?)
        """, (
            d.get("stem", ""),
            json.dumps(d.get("options", []), ensure_ascii=False) if isinstance(d.get("options"), list) else d.get("options", ""),
            d.get("answer", ""), d.get("analysis", ""),
            d.get("knowledge", "") if isinstance(d.get("knowledge"), str) else ",".join(d.get("knowledge", [])),
            d.get("confusion", ""), d.get("image", "")
        ))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/upload", methods=["POST"])
def api_upload():
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False}), 400
    name = f"{random.randint(100000,999999)}_{f.filename}"
    f.save(os.path.join(UPLOAD, name))
    return jsonify({"ok": True, "url": f"/uploads/{name}"})

@app.route("/uploads/<path:name>")
def serve_upload(name):
    return send_from_directory(UPLOAD, name)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)